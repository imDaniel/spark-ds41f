"""Compile the attention controls for GB10 without opening a CUDA device."""
from pathlib import Path
import subprocess
import tempfile

from vllm import tilelang_utils
tilelang_utils._ensure_tilelang_imported()
import tilelang
from tilelang import tvm
import triton
from triton.backends.compiler import GPUTarget
from triton.compiler import ASTSource

from spark_ds41.steering import ops, row_kernel
from spark_ds41.tilelang import ced, mhc


def build_triton(fn, types, constants, warps=8):
    keys = list(fn.arg_names)
    spec = dict(zip(keys, types + ["constexpr"] * len(constants), strict=True))
    source = ASTSource(fn, signature=spec, constexprs=constants)
    obj = triton.compile(source, target=GPUTarget("cuda", 121, 32),
                         options={"num_warps": warps, "enable_fp_fusion": False})
    image = obj.asm["cubin"]
    if not image.startswith(b"\x7fELF"):
        raise ValueError("Expected a CUDA binary")
    print("Triton", fn.__name__, constants, len(image), flush=True)


def build_tilelang(name, fn, *args, **kwargs):
    target = tvm.target.Target({"kind": "cuda", "arch": "sm_121"})
    tir = fn.get_tir(*args, **kwargs)
    if fn is mhc.project_streams and len(tir.params) != (15 if kwargs["steering"] else 11):
        raise ValueError("Unexpected mHC parameter layout")
    cfg = fn.pass_configs or {}
    with target, tvm.transform.PassContext(opt_level=3, config=cfg):
        artifact = tilelang.lower(tir, target=target, enable_device_compile=False)
    with tempfile.TemporaryDirectory() as temp:
        cu, cubin = Path(temp) / "test.cu", Path(temp) / "test.cubin"
        cu.write_text(artifact.kernel_source)
        base = Path(tilelang.__file__).resolve().parent
        subprocess.run([
            "nvcc", "-std=c++17", "--diag-suppress=20012", "--cubin", "-arch=sm_121a", "-O3",
            "-I", str(base / "src"), "-I", str(base / "3rdparty/cutlass/include"),
            "-o", str(cubin), str(cu)
        ], check=True)
        if not cubin.read_bytes().startswith(b"\x7fELF"):
            raise ValueError("Expected a TileLang CUDA binary")
        print("TileLang", name, len(tir.params), cubin.stat().st_size, flush=True)


def main():
    build_triton(row_kernel._row_scales_kernel,
                 ["*fp32", "*i64", "*i32", "*i1", "*fp32", "i32", "i32"],
                 {"BLOCK": 128}, 4)
    for world in (1, 4):
        static = {"HIDDEN": 5120, "WORLD": world, "BLOCK": 8192}
        build_triton(ops._dot_kernel, ["*bf16", "*fp32", "*fp32", "*fp32", "i32"], static)
        build_triton(ops._project_kernel,
                     ["*bf16", "*fp32", "*fp32", "*bf16", "i32", "i32", "fp32"], static)
    for world in (1, 4):
        for steering in (True, False):
            build_tilelang(f"post_pre TP{world} steering={steering}", mhc.project_streams,
                           5120, "post_pre", block_M=mhc.BLOCK_M, world=world, steering=steering)
    build_tilelang("CED rows", ced.copy_rows_kernel, *ced.packed_copy_rows_key("float32", (), False))


if __name__ == "__main__":
    main()

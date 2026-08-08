#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
  echo "KADE virtual environment not found."
  exit 1
fi

source .venv/bin/activate
export OPENBLAS_NUM_THREADS=1
export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1

python -m pip install --upgrade pip

python -m pip install --only-binary=:all: \
  "numpy>=1.24,<2.3" \
  "llvmlite==0.44.0" \
  "numba==0.61.2"

python -m pip install \
  "pymatting==1.1.15" \
  "onnxruntime==1.19.2" \
  "opencv-python-headless==4.10.0.84" \
  "pooch==1.8.2" \
  "requests==2.32.3" \
  "tqdm==4.67.1" \
  "jsonschema==4.23.0"

python -m pip install --no-deps "rembg==2.0.69"

python - <<'PY'
import cv2, llvmlite, numba, onnxruntime, rembg
print("KADE Background AI OK")
print("opencv", cv2.__version__)
print("numba", numba.__version__)
print("llvmlite", llvmlite.__version__)
print("onnxruntime", onnxruntime.__version__)
PY

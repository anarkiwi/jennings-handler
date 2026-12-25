#!/bin/sh
set -e
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
black --check jennings_handler tests tools
pylint --fail-under=10 jennings_handler tests tools
pysayme check --behaviour
pytest tests -n auto --dist=worksteal -q --cov=jennings_handler --cov-fail-under=85 "$@"

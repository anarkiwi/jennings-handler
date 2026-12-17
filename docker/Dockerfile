ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim-trixie AS deps
WORKDIR /src
COPY pyproject.toml .
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(p['dependencies'] + p['optional-dependencies']['dev']))" > /requirements.txt \
    && pip install --no-cache-dir -r /requirements.txt

FROM deps AS test
ENV OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
COPY . .
RUN pip install --no-cache-dir --no-deps -e .
CMD ["./check.sh"]

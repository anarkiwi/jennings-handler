ARG PYTHON_VERSION=3.12

FROM debian:trixie-slim AS exomizer
ARG EXOMIZER_TAG=3.1.2
RUN apt-get update && apt-get install -y --no-install-recommends \
        bison build-essential ca-certificates flex git \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${EXOMIZER_TAG} https://bitbucket.org/magli143/exomizer.git /exomizer \
    && make -C /exomizer/src exomizer

FROM python:${PYTHON_VERSION}-slim-trixie AS deps
WORKDIR /src
COPY pyproject.toml .
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(p['dependencies'] + p['optional-dependencies']['dev'] + p['optional-dependencies']['sid']))" > /requirements.txt \
    && pip install --no-cache-dir -r /requirements.txt

FROM deps AS roms
ENV VAGRANT_MOSES_ROMCACHE=/roms
RUN python -c "from vagrant_moses import roms; \
[print(roms.fetch_rom(n)) for n in ('basic', 'chargen', 'kernal', *roms.DRIVE_ROMS)]"

FROM roms AS test
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core fonts-dejavu-mono \
    && rm -rf /var/lib/apt/lists/*
ENV DEJAVU=/usr/share/fonts/truetype/dejavu
ENV OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
COPY --from=exomizer /exomizer/src/exomizer /usr/local/bin/exomizer
COPY . .
RUN pip install --no-cache-dir --no-deps -e .
CMD ["./check.sh"]

ARG PYTHON_VERSION=3.12

FROM debian:trixie-slim AS exomizer
ARG EXOMIZER_TAG=3.1.2
RUN apt-get update && apt-get install -y --no-install-recommends \
        bison build-essential ca-certificates flex git \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${EXOMIZER_TAG} https://bitbucket.org/magli143/exomizer.git /exomizer \
    && make -C /exomizer/src exomizer

RUN git init /pu \
    && git -C /pu fetch --depth 1 https://github.com/mist64/pucrunch.git c64424c52e4ea7312b0986de007f784548cf6365 \
    && git -C /pu checkout FETCH_HEAD && make -C /pu
RUN git init /bb \
    && git -C /bb fetch --depth 1 https://github.com/luigidifraia/ByteBoozer2.git 2fb40ffbba7e83a311ec8a37316fb75119594cab \
    && git -C /bb checkout FETCH_HEAD && make -C /bb/b2
RUN git init /ts \
    && git -C /ts fetch --depth 1 https://github.com/tonysavon/TSCrunch.git 16f7376d04c91b71477cd2159b4dedf0f1d8995c \
    && git -C /ts checkout FETCH_HEAD && cc -O2 /ts/tscrunch.c -lm -o /ts/tscrunch

FROM python:${PYTHON_VERSION}-slim-trixie AS deps
WORKDIR /src
COPY pyproject.toml .
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(p['dependencies'] + [dep for extra in ('dev', 'sid', 'refs') for dep in p['optional-dependencies'][extra]]))" > /requirements.txt \
    && pip install --no-cache-dir -r /requirements.txt

FROM deps AS roms
ENV VAGRANT_MOSES_ROMCACHE=/cache/roms PYSID_TUNECACHE=/cache
RUN python -c "from vagrant_moses import roms; \
[print(roms.fetch_rom(n)) for n in ('basic', 'chargen', 'kernal', 'poweron', *roms.DRIVE_ROMS)]"

FROM roms AS fixtures
ENV FIXTURECACHE_DIR=/fixtures
COPY fixtures.toml .
RUN python -c "from fixturecache import Cache, Manifest; \
    fixtures = Manifest.load('fixtures.toml'); cache = Cache(); \
    [cache.resolve(fixtures[name]) for name in ('defmon', 'sentinel')]"
ENV FIXTURECACHE_OFFLINE=1

FROM fixtures AS llvm
ARG LLVM_VERSION=22
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg \
    && curl -fsSL https://apt.llvm.org/llvm-snapshot.gpg.key | gpg --dearmor -o /usr/share/keyrings/llvm.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/llvm.gpg] https://apt.llvm.org/trixie/ llvm-toolchain-trixie-${LLVM_VERSION} main" > /etc/apt/sources.list.d/llvm.list \
    && apt-get update && apt-get install -y --no-install-recommends mlir-${LLVM_VERSION}-tools llvm-${LLVM_VERSION} \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/usr/lib/llvm-${LLVM_VERSION}/bin:${PATH}"
RUN irbridge resolve --major "${LLVM_VERSION}" --directory "/usr/lib/llvm-${LLVM_VERSION}/bin" \
    --tool mlir-opt --tool mlir-translate --tool opt > /usr/local/share/llvm-toolchain.json

FROM llvm AS analyzer
RUN apt-get update && apt-get install -y --no-install-recommends g++ llvm-${LLVM_VERSION}-dev
RUN src=$(python -c 'from importlib.resources import files; print(files("deity_informant") / "_llvm")') \
    && LLVM_CONFIG=llvm-config-${LLVM_VERSION} sh "$src/build-di-state.sh" /di-state

FROM llvm AS test
COPY --from=analyzer /di-state /usr/local/bin/
RUN python -c 'from deity_informant.cgen import mlir; assert mlir.runner() == []'
ENV OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
COPY --from=exomizer /exomizer/src/exomizer /usr/local/bin/exomizer
COPY --from=exomizer /pu/pucrunch /bb/b2/b2 /ts/tscrunch /usr/local/bin/
COPY . .
RUN pip install --no-cache-dir --no-deps -e .
CMD ["./check.sh", "--fixture-required", "-m", "not local_hvsc"]

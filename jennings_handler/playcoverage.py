"""PSID coverage for consumers needing per-byte hits, def-use chains and untaken branches."""

import multiprocessing
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import dejennings
import numpy as np
from deity_informant_evidence import coverage as jcov
from deity_informant_evidence.components import MAX_CYCLES
from tqdm import tqdm
from vagrant_moses import memmap

from . import psid
from .load import sid_image


def _cover(data, song, frames, init):
    mpu = jcov.CoverageMPU()
    if init:
        mpu.memory = list(psid.boot_ram(data))
        jcov.call(
            mpu,
            psid.psid_parts(data)[1],
            song,
            max_steps=MAX_CYCLES,
            counter=(memmap.VIC_RASTER, 64),
        )
    cov = mpu.cov
    _, mem, play = psid.boot(data, song)
    mpu = jcov.CoverageMPU()
    mpu.cov = cov
    mpu.memory = list(bytes(mem.ram))
    for _ in range(frames):
        jcov.call(mpu, play)
    return mpu.cov


def _save(data, song, frames, init, path):
    _cover(data, song, frames, init).save(path)
    return path


def coverage(data, frames, song=None, jobs=1, init=False):
    """Union of play coverage maps, optionally including init. Songs are zero based."""
    picked = psid.default_song(data) if song is None else song
    songs = [picked] if isinstance(picked, int) else list(picked)
    counts = [frames] * len(songs) if isinstance(frames, int) else list(frames)
    tasks = list(zip(songs, counts, strict=True))
    cov = jcov.CoverageMap()
    with tqdm(total=sum(counts), desc="cover", unit="call") as progress:
        if jobs == 1 or len(tasks) < 2:
            for index, count in tasks:
                cov |= _cover(data, index, count, init)
                progress.update(count)
            return cov
        with (
            tempfile.TemporaryDirectory() as tmp,
            ProcessPoolExecutor(
                min(jobs, len(tasks)), mp_context=multiprocessing.get_context("forkserver")
            ) as pool,
        ):
            pending = {
                pool.submit(_save, data, index, count, init, Path(tmp) / f"{i}.npz"): count
                for i, (index, count) in enumerate(tasks)
            }
            for task in as_completed(pending):
                cov |= jcov.CoverageMap.load(task.result())
                progress.update(pending[task])
    return cov


def listing(data, frames, song=None, jobs=1, cov=None):
    """Descend from header and slot entries using only the requested coverage."""
    if cov is None:
        cov = coverage(data, frames, song, jobs)
    oracle = dejennings.Oracle(
        executed=frozenset(np.flatnonzero(cov.flags & jcov.EXEC).tolist()),
        edges=frozenset(cov.edges),
        entries=frozenset(cov.entries),
    )
    return dejennings.descend(sid_image(data), oracle=oracle)


def code_bytes(data, cov):
    return listing(data, 0, cov=cov).code_bytes()


def one_way(data, cov):
    """Branch PCs and targets never taken under the supplied coverage."""
    return jcov.one_way(cov, sid_image(data).mem)

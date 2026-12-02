from pathlib import Path

import pytest

from fieldkit.agent import data_dir
from fieldkit.retrieval import build_retriever, load_corpus
from fieldkit.tools import load_fleet

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def retriever():
    return build_retriever(load_corpus(data_dir() / "runbooks"))


@pytest.fixture()
def fleet():
    return load_fleet(data_dir() / "fleet_state.json")

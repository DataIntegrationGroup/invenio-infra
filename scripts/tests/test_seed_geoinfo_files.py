"""Tests for scripts/seed_geoinfo.py's download list for lettered volumes. No network.

    python3 -m pytest scripts/tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import seed_geoinfo as sg  # noqa: E402

BASE = "https://geoinfo.nmt.edu/publications/openfile/downloads/400-499/444/"


def files(*names):
    return [{"url": BASE + n, "size": 1} for n in names]


def names(fs):
    return [f["url"].rsplit("/", 1)[-1] for f in fs]


def test_lettered_volume_drops_sibling_volumes_files():
    # GeoInfo's OFR 444H page lists 444A-E's PDFs.
    got = sg.own_volume_files("444H", files("ofr_444a.pdf", "ofr_444e.pdf", "ofr_444h.pdf",
                                            "OFR_444H_logs.zip", "ofr_4444b.pdf", "plate1.pdf"))
    assert names(got) == ["ofr_444h.pdf", "OFR_444H_logs.zip", "ofr_4444b.pdf", "plate1.pdf"]


def test_lettered_volume_with_only_siblings_files_gets_none():
    assert sg.own_volume_files("444H", files("ofr_444a.pdf", "ofr_444b.pdf")) == []


def test_unlettered_number_keeps_everything():
    fs = files("ofr_444a.pdf", "ofr_444b.pdf")
    assert sg.own_volume_files("444", fs) == fs

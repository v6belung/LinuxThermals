import json

from linuxthermals import config as C


def test_defaults_when_missing(tmp_path):
    cfg = C.load(str(tmp_path / "nope.json"))
    assert cfg.interval_s == 2 and cfg.range_s == 900 and cfg.visible == {}


def test_roundtrip(tmp_path):
    p = str(tmp_path / "c" / "config.json")
    cfg = C.Config()
    cfg.visible = {"nct/fan1": True, "nvme/temp1": False}
    cfg.range_s = 3600
    C.save(cfg, p)
    raw = json.load(open(p))
    assert raw["sensors"]["nct/fan1"] == {"visible": True}
    back = C.load(p)
    assert back.range_s == 3600
    assert back.visible == cfg.visible


def test_bad_entries_drop_only_themselves(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "interval_s": "fast", "range_s": 1234, "window_size": [5, 5],
        "sensors": {
            "good": {"label": "Intake", "visible": True},    # old label: ignored
            "badtype": "nope",
            "badfields": {"label": 5, "visible": "yes"},
        },
    }))
    cfg = C.load(str(p))
    assert cfg.interval_s == 2 and cfg.range_s == 900 and cfg.window_size == (1100, 680)
    assert cfg.visible == {"good": True}


def test_corrupt_file_gives_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{oops")
    assert C.load(str(p)).visible == {}

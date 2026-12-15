import dataclasses
import math
import tomllib

import pytest

from levi.live import config as cfg

POLL_FIELDS = (
    ("service", "once_poll_s"),
    ("vllm", "health_ttl_s"),
    ("vllm", "stop_poll_s"),
)

INVALID_PY_VALUES = (
    0,
    0.0,
    -0.0,
    -0.5,
    float("nan"),
    -float("nan"),
    float("inf"),
    float("-inf"),
    math.nextafter(3600.0, math.inf),
    3600.1,
    10**400,
    -(10**400),
    pytest.param(10**5000, id="huge-int-5000"),
    True,
    False,
    "1.0",
    None,
    [1.0],
)

INVALID_TOML_LITERALS = (
    "0",
    "0.0",
    "-0.0",
    "-0.5",
    "nan",
    "+nan",
    "-nan",
    "inf",
    "+inf",
    "-inf",
    "3600.1",
    "1e400",
    "-1e400",
    "true",
    "false",
    '"1.0"',
)


@pytest.mark.parametrize(("section", "key"), POLL_FIELDS)
@pytest.mark.parametrize("bad", INVALID_PY_VALUES)
def test_poll_bounds_rejects_invalid_python_values_in_from_dict_and_validate(
    section, key, bad
):
    full_key = f"{section}.{key}"
    with pytest.raises(ValueError) as exc_parse:
        cfg.from_dict({section: {key: bad}})
    assert full_key in str(exc_parse.value)

    base = cfg.Config()
    mutated = dataclasses.replace(
        base, **{section: dataclasses.replace(getattr(base, section), **{key: bad})}
    )
    with pytest.raises(ValueError) as exc_val:
        mutated.validate()
    assert full_key in str(exc_val.value)


@pytest.mark.parametrize(("section", "key"), POLL_FIELDS)
@pytest.mark.parametrize("literal", INVALID_TOML_LITERALS)
def test_poll_bounds_rejects_invalid_toml_literals_via_load(
    tmp_path, section, key, literal
):
    path = tmp_path / "live.toml"
    path.write_text(f"[{section}]\n{key} = {literal}\n", encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        cfg.load(path)
    assert f"{section}.{key}" in str(exc.value)


def test_poll_bounds_reports_all_invalid_keys_together_on_validate():
    base = cfg.Config()
    bad = dataclasses.replace(
        base,
        service=dataclasses.replace(base.service, once_poll_s=0.0),
        vllm=dataclasses.replace(
            base.vllm, health_ttl_s=float("nan"), stop_poll_s=3600.1
        ),
    )
    with pytest.raises(ValueError) as exc:
        bad.validate()
    msg = str(exc.value)
    assert "service.once_poll_s" in msg
    assert "vllm.health_ttl_s" in msg
    assert "vllm.stop_poll_s" in msg


@pytest.mark.parametrize(("section", "key"), POLL_FIELDS)
@pytest.mark.parametrize("good", (1e-6, 0.05, 2, 12.5, 3600, 3600.0))
def test_poll_bounds_accepts_valid_values_and_roundtrips_with_omit_compat(
    tmp_path, section, key, good
):
    default = cfg.Config()
    default_parsed = tomllib.loads(cfg.render(default))
    assert key not in default_parsed.get(section, {})

    parsed = cfg.from_dict({section: {key: good}})
    val = getattr(getattr(parsed, section), key)
    assert isinstance(val, float) and val == float(good)

    rendered = cfg.render(parsed)
    re_parsed = tomllib.loads(rendered)
    assert key in re_parsed.get(section, {})
    assert cfg.from_dict(re_parsed) == parsed

    path = tmp_path / "live.toml"
    path.write_text(rendered, encoding="utf-8")
    assert dataclasses.replace(cfg.load(path), path=None) == parsed

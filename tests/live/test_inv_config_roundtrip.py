# INV-23: levi.live.config OMIT_AT_DEFAULT / OMIT_TABLES_AT_DEFAULT backward-compat & round-trip proof.
import dataclasses
import tomllib

from levi.agent.schema import ProviderConfig
from levi.automatic import provider_model as pm
from levi.live import config as cfg


def _make_frozen_spec(tmp_path):
    profile = ProviderConfig(
        name="inv23-vlm",
        kind="openai-local",
        base_url="http://127.0.0.1:18100",
        model="test-model",
        model_digest="a" * 64,
        max_images=2,
        allow_localhost=True,
        vision=True,
        structured_output=True,
    )
    contract = {
        "id": "inv23-initial",
        "version": "1",
        "status": "confirmed",
        "predicates": {"required": ["ready"], "optional": []},
        "observations": {"preferred": ["side"], "require_visible_evidence": True},
    }
    definitions = {"ready": "Witness predicate for INV-23 round-trip."}
    spec = pm.freeze(
        {
            "schema": pm.SPEC_SCHEMA,
            "id": "inv23-provider",
            "version": "1",
            "run_id": "inv23-run",
            "plan_sha256": "b" * 64,
            "contract": contract,
            "definitions": definitions,
            "source": {
                "ref": "inv23-fixture",
                "sha256": pm.digest({"contract": contract, "definitions": definitions}),
            },
            "provider": profile.model_dump(mode="json"),
            "deadlines_ns": {
                "scene": 5_000_000_000,
                "reset_final": 5_000_000_000,
                "reset_active": 3_000_000_000,
            },
            "image_budget": 2,
            "max_output_tokens": 512,
            "observation_max_age_ns": 1_000_000_000,
            "validity_ns": 1_000_000_000,
        }
    )
    out = tmp_path / "frozen.json"
    out.write_bytes(spec.data)
    return str(out)


def _witness_values(tmp_path):
    return {
        ("gpu", "quiet_states"): ["standby"],
        ("gpu", "quiet_pause_s"): 12.5,
        ("gpu", "policy_extra_ports"): [9100],
        ("vllm", "nice"): 19,
        ("vllm", "cpus"): "0-1",
        ("vllm", "gpu_retry_s"): 7.0,
        ("vllm", "gpu_wait_max_s"): 45.0,
        ("vllm", "health_ttl_s"): 3.5,
        ("vllm", "stop_poll_s"): 0.25,
        ("service", "once_poll_s"): 0.5,
        ("online", "pressure_avg10_max"): 4.0,
        ("online", "pressure_kinds"): ["cpu", "io"],
        ("online", "aeri_specs"): [_make_frozen_spec(tmp_path)],
    }


def test_inv23_omit_at_default_set_matches_exhaustive_witness_table(tmp_path):
    assert set(_witness_values(tmp_path)) == set(cfg.OMIT_AT_DEFAULT)


def test_inv23_default_render_omits_all_new_keys_and_tables_and_roundtrips():
    default = cfg.Config()
    rendered = cfg.render(default)
    parsed = tomllib.loads(rendered)
    for section, key in cfg.OMIT_AT_DEFAULT:
        assert key not in parsed.get(section, {}), (
            f"default render leaked {section}.{key}"
        )
    for table in cfg.OMIT_TABLES_AT_DEFAULT:
        parts = table.split(".")
        cur = parsed
        for part in parts[:-1]:
            cur = cur.get(part, {})
        assert parts[-1] not in cur, f"default render leaked table {table}"
    assert cfg.from_dict(parsed) == default
    assert cfg.from_dict(tomllib.loads(cfg.render(default, full=True))) == default


def test_inv23_every_non_default_omittable_field_renders_and_roundtrips_identically(
    tmp_path,
):
    base = cfg.Config()
    for (section, key), value in _witness_values(tmp_path).items():
        sub = getattr(base, section)
        mutated = dataclasses.replace(
            base, **{section: dataclasses.replace(sub, **{key: value})}
        )
        rendered = cfg.render(mutated)
        parsed = tomllib.loads(rendered)
        assert key in parsed.get(section, {}), (
            f"mutated {section}.{key} missing from render"
        )
        roundtripped = cfg.from_dict(parsed)
        assert roundtripped == mutated, (section, key, roundtripped, mutated)

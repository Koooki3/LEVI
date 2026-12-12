"""``levi/marvel0/command.py``: the closed-schema renderer of the demo client
command. The command is text to copy: nothing is executed or read here. Golden
tests for the default form and for every bound of the form; the flags that
guard the arm come from the site file alone."""

import ast
import json
import math
import re
import shlex
from pathlib import Path

import pytest
from site_sample import make_site

from levi.marvel0 import command as C
from levi.marvel0 import models as M

PROMPT = "pick the eggplant in the blue plate"
ROOT = Path(__file__).resolve().parents[2]
SCRIPT = "examples/fr3_local/run_robotiq_client_collect_data.py"


def model(**kw):
    base = {
        "id": "pi05_fr3_all_step49999",
        "config": "pi05_fr3_all_state",
        "cfg_capable": False,
        "restricted": False,
        "verified": True,
        "step": None,
        "version": None,
        "variant": None,
        "size_bytes": 1,
        "warnings": (),
    }
    return M.Model(**{**base, **kw})


def form_for(tmp_path, body=None, site=None, mdl=None, **override):
    site = site or make_site(tmp_path, **override)
    mdl = mdl or model()
    return site, mdl, C.validate(site, mdl, {"prompt": PROMPT, **(body or {})})


def rendered(tmp_path, body=None, **kw):
    site, mdl, form = form_for(tmp_path, body, **kw)
    return C.render(site, mdl, form)


def refused(tmp_path, body, **kw):
    """The FormError of validating ``body`` on the sample site."""
    site = kw.pop("site", None) or make_site(tmp_path)
    mdl = kw.pop("mdl", None) or model()
    with pytest.raises(C.FormError) as caught:
        C.validate(site, mdl, {"prompt": PROMPT, **body})
    return caught.value


def golden_argv(tmp_path, tail=None):
    root = tmp_path / "rollouts"
    return [
        "env",
        "-u",
        "VIRTUAL_ENV",
        "no_proxy=localhost,127.0.0.1,::1",
        "uv",
        "run",
        "--no-sync",
        "--with",
        "pyrealsense2==2.55.1.6486",
        "python",
        SCRIPT,
        "--remote-host=127.0.0.1",
        "--remote-port=8000",
        "--view-camera-id=262622274256",
        "--wrist-camera-id=262622275490",
        "--franka-server-url=http://127.0.0.1:5000/",
        f"--prompt={PROMPT}",
        "--max-timesteps=500",
        "--eval-num=5",
        "--min-z=0.025",
        "--home-pose",
        "0.481902",
        "-0.011145",
        "0.235951",
        "3.119139",
        "0.008288",
        "-0.883962",
        "--home-duration-s=3.0",
        "--max-xy=0.85",
        "--max-step-m=0.1",
        "--max-step-rad=0.35",
        "--rx-range",
        "1.5",
        "4.03",
        "--ry-range",
        "-0.74",
        "0.96",
        "--rz-range",
        "-2.44",
        "0.77",
        "--binarize-gripper",
        "--require-matching-server",
        "--no-allow-unknown-prompt",
        "--levi-mode=off",
        "--new",
        "--no-step-by-step",
        *(tail or ["--rtc", "--rtc-execute-horizon=6"]),
        f"--rollout-root={root}",
        "--rollout-group=pi05_fr3_all_step49999_rtc_demo",
        "--eval-note=marvel0 page: pi05_fr3_all_step49999 rtc=on horizon=6",
    ]


# --- the golden command ---------------------------------------------------------------


def test_the_default_form_renders_the_documented_command(tmp_path):
    preview = rendered(tmp_path)
    assert preview.argv == golden_argv(tmp_path)
    assert preview.cwd == str(tmp_path / "openpi")
    assert preview.env == ["no_proxy=localhost,127.0.0.1,::1"]


def test_the_command_text_is_exactly_this(tmp_path):
    root = tmp_path / "rollouts"
    expected = f"""\
cd {tmp_path / "openpi"} && \\
  env -u VIRTUAL_ENV no_proxy=localhost,127.0.0.1,::1 \\
  uv run --no-sync --with pyrealsense2==2.55.1.6486 python {SCRIPT} \\
  --remote-host=127.0.0.1 --remote-port=8000 --view-camera-id=262622274256 --wrist-camera-id=262622275490 --franka-server-url=http://127.0.0.1:5000/ \\
  '--prompt={PROMPT}' \\
  --max-timesteps=500 --eval-num=5 --min-z=0.025 \\
  --home-pose 0.481902 -0.011145 0.235951 3.119139 0.008288 -0.883962 --home-duration-s=3.0 \\
  --max-xy=0.85 --max-step-m=0.1 --max-step-rad=0.35 --rx-range 1.5 4.03 --ry-range -0.74 0.96 --rz-range -2.44 0.77 \\
  --binarize-gripper --require-matching-server --no-allow-unknown-prompt \\
  --levi-mode=off --new --no-step-by-step --rtc --rtc-execute-horizon=6 \\
  --rollout-root={root} --rollout-group=pi05_fr3_all_step49999_rtc_demo '--eval-note=marvel0 page: pi05_fr3_all_step49999 rtc=on horizon=6'"""
    assert rendered(tmp_path).command == expected


def test_the_text_splits_back_into_the_argv(tmp_path):
    preview = rendered(tmp_path)
    words = shlex.split(preview.command.replace("\\\n", " "))
    assert words == ["cd", str(tmp_path / "openpi"), "&&", *preview.argv]


def test_the_prompt_is_one_element_with_its_flag(tmp_path):
    preview = rendered(tmp_path, {"prompt": "stack the plates of same color together"})
    assert "--prompt=stack the plates of same color together" in preview.argv
    assert sum(t.startswith("--prompt") for t in preview.argv) == 1


def test_a_tricky_but_allowed_text_is_still_one_quoted_word(tmp_path):
    body = {"prompt": "put 3 screws; then (stop) & wait | #1 <ok> *", "note": "a;b&c|d"}
    preview = rendered(tmp_path, body)
    words = shlex.split(preview.command.replace("\\\n", " "))
    assert words[3:] == preview.argv
    assert "--prompt=put 3 screws; then (stop) & wait | #1 <ok> *" in words
    assert "--eval-note=a;b&c|d" in words


def test_every_flag_is_one_token_and_only_the_tuple_flags_spread(tmp_path):
    argv = rendered(tmp_path).argv[len(C.PREFIX) :]
    kinds = {flag: kind for flag, kind, _ in C.FLAGS}
    seen, i = [], 0
    while i < len(argv):
        name = argv[i].partition("=")[0]
        if name.startswith("--no-") and "--" + name[5:] in kinds:
            name = "--" + name[5:]
        assert name in kinds, argv[i]
        seen.append(name)
        if kinds[name] == "value":
            assert "=" in argv[i]
        elif kinds[name] == "switch":
            assert "=" not in argv[i]
        else:
            assert "=" not in argv[i]
            numbers = argv[i + 1 : i + 1 + C.TUPLE_ARITY[name]]
            assert len(numbers) == C.TUPLE_ARITY[name]
            assert all(not t.startswith("--") for t in numbers)
            i += C.TUPLE_ARITY[name]
        i += 1
    assert len(seen) == len(set(seen))


def test_rtc_off_renders_the_open_loop_horizon(tmp_path):
    preview = rendered(tmp_path, {"rtc": False})
    assert "--open-loop-horizon=6" in preview.argv
    assert "--rtc" not in preview.argv
    assert not any(t.startswith("--rtc-execute-horizon") for t in preview.argv)
    assert "--rollout-group=pi05_fr3_all_step49999_demo" in preview.argv
    assert (
        "--eval-note=marvel0 page: pi05_fr3_all_step49999 rtc=off horizon=6"
        in preview.argv
    )


def test_rtc_on_has_no_open_loop_horizon(tmp_path):
    argv = rendered(tmp_path).argv
    assert not any(t.startswith("--open-loop-horizon") for t in argv)


def test_the_given_values_are_used(tmp_path):
    body = {
        "max_steps": 1200,
        "eval_num": 20,
        "min_z": 0.06,
        "rtc_horizon": 5,
        "rollout_group": "my_group-1.a",
        "note": "morning check",
    }
    argv = rendered(tmp_path, body).argv
    for token in (
        "--max-timesteps=1200",
        "--eval-num=20",
        "--min-z=0.06",
        "--rtc-execute-horizon=5",
        "--rollout-group=my_group-1.a",
        "--eval-note=morning check",
    ):
        assert token in argv


def test_the_defaults_come_from_the_site(tmp_path):
    site = make_site(
        tmp_path,
        caps={
            "max_steps_default": 700,
            "eval_num_default": 7,
            "rtc_horizon_default": 4,
        },
        safety={"min_z_default": 0.04},
    )
    argv = rendered(tmp_path, site=site).argv
    for token in (
        "--max-timesteps=700",
        "--eval-num=7",
        "--min-z=0.04",
        "--rtc-execute-horizon=4",
    ):
        assert token in argv
    off = rendered(
        tmp_path,
        {"rtc": False},
        site=make_site(tmp_path, caps={"open_loop_default": 3}),
    ).argv
    assert "--open-loop-horizon=3" in off


# --- the bounds ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0, -1, 0.0, -0.5])
def test_min_z_must_be_positive(tmp_path, value):
    error = refused(tmp_path, {"min_z": value})
    assert (error.code, error.field) == ("min_z_not_positive", "min_z")


@pytest.mark.parametrize("value", [0.01, 0.0249, 1e-9])
def test_min_z_cannot_go_below_the_site_floor(tmp_path, value):
    assert refused(tmp_path, {"min_z": value}).code == "min_z_below_floor"


@pytest.mark.parametrize("value", [0.235951, 0.24, 0.5, 5])
def test_min_z_must_stay_below_the_home_height(tmp_path, value):
    assert refused(tmp_path, {"min_z": value}).code == "min_z_above_home"


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_min_z_must_be_a_finite_number(tmp_path, value):
    assert refused(tmp_path, {"min_z": value}).code == "invalid_type"


@pytest.mark.parametrize("value", [True, "0.03", [0.03], {"z": 1}])
def test_min_z_must_be_a_number(tmp_path, value):
    assert refused(tmp_path, {"min_z": value}).code == "invalid_type"


def test_min_z_is_checked_as_it_is_written(tmp_path):
    # Written with ten significant digits: a value that rounds up to the home
    # height is refused as above it, not accepted and then failed late.
    assert refused(tmp_path, {"min_z": 0.23595099999999999}).code == "min_z_above_home"
    assert form_for(tmp_path, {"min_z": 0.025 + 1e-13})[2].min_z == 0.025
    assert form_for(tmp_path, {"min_z": 0.05 + 0.1})[2].min_z == 0.15


@pytest.mark.parametrize("value", [0.025, 0.03, 0.05325, 0.2359])
def test_min_z_between_the_floor_and_home_is_taken(tmp_path, value):
    _, _, form = form_for(tmp_path, {"min_z": value})
    assert form.min_z == value


def test_the_floor_can_be_raised_by_the_site(tmp_path):
    site = make_site(tmp_path, safety={"min_z_floor": 0.05, "min_z_default": 0.05})
    error = refused(tmp_path, {"min_z": 0.03}, site=site)
    assert error.code == "min_z_below_floor"


@pytest.mark.parametrize("value", [0, -3, 3001, 10**9])
def test_max_steps_out_of_range(tmp_path, value):
    error = refused(tmp_path, {"max_steps": value})
    assert (error.code, error.field) == ("max_steps_out_of_range", "max_steps")


@pytest.mark.parametrize("value", [1, 500, 3000])
def test_max_steps_in_range(tmp_path, value):
    assert form_for(tmp_path, {"max_steps": value})[2].max_steps == value


@pytest.mark.parametrize("value", [0, -1, 51, 10**6])
def test_eval_num_out_of_range(tmp_path, value):
    assert refused(tmp_path, {"eval_num": value}).code == "eval_num_out_of_range"


@pytest.mark.parametrize("value", [1, 5, 50])
def test_eval_num_in_range(tmp_path, value):
    assert form_for(tmp_path, {"eval_num": value})[2].eval_num == value


@pytest.mark.parametrize("field", ["max_steps", "eval_num", "rtc_horizon"])
@pytest.mark.parametrize("value", [True, "6", 6.5, 6.0, [6]])
def test_whole_numbers_must_be_whole_numbers(tmp_path, field, value):
    assert refused(tmp_path, {field: value}).code == "invalid_type"


@pytest.mark.parametrize("value", [0, -2, 9, 11])
def test_the_rtc_horizon_is_bounded_by_the_site(tmp_path, value):
    error = refused(tmp_path, {"rtc": True, "rtc_horizon": value})
    assert (error.code, error.field) == ("rtc_horizon_out_of_range", "rtc_horizon")


@pytest.mark.parametrize("value", [1, 6, 8])
def test_the_rtc_horizon_in_range(tmp_path, value):
    assert form_for(tmp_path, {"rtc_horizon": value})[2].rtc_horizon == value


@pytest.mark.parametrize("value", [0, 11])
def test_the_open_loop_horizon_is_bounded_by_the_site(tmp_path, value):
    error = refused(tmp_path, {"rtc": False, "rtc_horizon": value})
    assert error.code == "rtc_horizon_out_of_range"


def test_the_open_loop_horizon_may_be_larger_than_the_rtc_one(tmp_path):
    assert form_for(tmp_path, {"rtc": False, "rtc_horizon": 9})[2].rtc_horizon == 9
    assert (
        refused(tmp_path, {"rtc": True, "rtc_horizon": 9}).code
        == "rtc_horizon_out_of_range"
    )


@pytest.mark.parametrize("value", [1, "true", [True], 0])
def test_rtc_is_a_boolean(tmp_path, value):
    assert refused(tmp_path, {"rtc": value}).code == "invalid_type"


@pytest.mark.parametrize(
    "value",
    ["", "a b", "../x", "a/b", "-x", ".x", "a" * 81, "a..b", "x\n", "ü", "a$b", "a'b"],
)
def test_the_rollout_group_is_a_strict_slug(tmp_path, value):
    error = refused(tmp_path, {"rollout_group": value})
    assert (error.code, error.field) == ("rollout_group_invalid", "rollout_group")


@pytest.mark.parametrize(
    "value", ["pi05_fr3_all_step49999_rtc_demo", "A", "a.b-c_d", "a" * 80, "g1"]
)
def test_a_good_rollout_group(tmp_path, value):
    assert form_for(tmp_path, {"rollout_group": value})[2].rollout_group == value


def test_the_catalog_offers_exactly_the_names_whose_default_form_is_accepted(
    tmp_path,
):
    # The catalog leaves out a folder whose default group is over the form's
    # 80 characters: its default form would be refused. The two limits are one,
    # for every default form the page can send (review 2026-11-01: a 67-71
    # character id was offered, and its v2 default form was refused).
    site = make_site(tmp_path)
    forms = {
        "rtc": {"rtc": True},
        "plain": {"rtc": False},
        "vlash": {"inference_mode": "vlash"},
        "accel": {"chunk_accel": True},
        "accel_v2": {"chunk_accel": True, "chunk_accel_rule": "v2"},
        "accel3": {
            "chunk_accel": True,
            "chunk_accel_rule": "v3",
            "inference_mode": "plain",
        },
        "rtc_accel3": {
            "chunk_accel": True,
            "chunk_accel_rule": "v3",
            "inference_mode": "rtc",
        },
        "vlash_accel3": {
            "chunk_accel": True,
            "chunk_accel_rule": "v3",
            "inference_mode": "vlash",
        },
    }
    for length in range(60, 81):
        name = "m" * (length - len("_step49999")) + "_step49999"
        accepted = {}
        for mode, body in forms.items():
            try:
                C.validate(site, model(id=name), {"prompt": PROMPT, **body})
                accepted[mode] = True
            except C.FormError as error:
                assert error.code == "rollout_group_invalid", (length, mode)
                accepted[mode] = False
        assert M.default_group_fits(name) == all(accepted.values()), length
        assert M.default_group_fits(name) == (length <= 62), length
    # the longest default group is v3's "<name>_vlash_accel3_demo": 62 + 18 = 80, 63 + 18 = 81
    assert len(M.default_group("m" * 62, "vlash_accel3")) == 80
    assert len(M.default_group("m" * 66, "accel_v2")) == 80


def test_the_rollout_group_defaults_from_the_model_and_the_mode(tmp_path):
    assert form_for(tmp_path)[2].rollout_group == "pi05_fr3_all_step49999_rtc_demo"
    off = form_for(tmp_path, {"rtc": False})[2]
    assert off.rollout_group == "pi05_fr3_all_step49999_demo"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "x" * 201,
        "a'b",
        'a"b',
        "a\\b",
        "a$b",
        "a`b",
        "a!b",
        "a\nb",
        "a\tb",
        "a\x00b",
        "a\x7fb",
    ],
)
def test_a_bad_note(tmp_path, value):
    error = refused(tmp_path, {"note": value})
    assert (error.code, error.field) == ("note_invalid", "note")
    assert error.extra["reason"] in {
        "empty",
        "too_long",
        "forbidden_char",
        "control_char",
    }


def test_a_note_cannot_start_with_a_dash_either(tmp_path):
    assert refused(tmp_path, {"note": "-x"}).code == "note_invalid"


def test_a_note_is_trimmed(tmp_path):
    assert form_for(tmp_path, {"note": "  morning check \n"})[2].note == "morning check"


def test_the_default_note_names_the_model_the_mode_and_the_horizon(tmp_path):
    assert (
        form_for(tmp_path)[2].note
        == "marvel0 page: pi05_fr3_all_step49999 rtc=on horizon=6"
    )
    off = form_for(tmp_path, {"rtc": False, "rtc_horizon": 4})[2]
    assert off.note == "marvel0 page: pi05_fr3_all_step49999 rtc=off horizon=4"


# --- task instructions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,reason",
    [
        ("", "empty"),
        ("  ", "empty"),
        ("x" * 301, "too_long"),
        ("-x", "leading_dash"),
        ("--prompt=x", "leading_dash"),
        ("a'b", "forbidden_char"),
        ('a"b', "forbidden_char"),
        ("a\\b", "forbidden_char"),
        ("a$b", "forbidden_char"),
        ("a`b", "forbidden_char"),
        ("a!b", "forbidden_char"),
        ("a\nb", "control_char"),
        ("a\tb", "control_char"),
        ("a\x00b", "control_char"),
        ("a\x7fb", "control_char"),
    ],
)
def test_a_bad_task_instruction_names_the_reason(tmp_path, text, reason):
    error = refused(tmp_path, {"prompt": text})
    assert (error.code, error.field) == ("prompt_invalid", "prompt")
    assert error.extra == {"reason": reason}


def test_a_missing_task_instruction_is_empty(tmp_path):
    site, mdl = make_site(tmp_path), model()
    with pytest.raises(C.FormError) as caught:
        C.validate(site, mdl, {})
    assert caught.value.code == "prompt_invalid" and caught.value.extra == {
        "reason": "empty"
    }


def test_a_task_instruction_must_be_text(tmp_path):
    assert refused(tmp_path, {"prompt": 5}).code == "invalid_type"


def test_the_site_known_instructions_are_accepted(tmp_path):
    site = make_site(tmp_path)
    for text in site.prompts.known:
        assert form_for(tmp_path, {"prompt": text}, site=site)[2].prompt == text


def test_the_instruction_is_trimmed_before_it_is_checked(tmp_path):
    assert form_for(tmp_path, {"prompt": f"  {PROMPT} \n"})[2].prompt == PROMPT
    assert refused(tmp_path, {"prompt": "  -x"}).extra == {"reason": "leading_dash"}


def test_the_site_caps_the_length_of_an_instruction(tmp_path):
    site = make_site(tmp_path, caps={"prompt_max_chars": 20})
    assert refused(tmp_path, {"prompt": "x" * 21}, site=site).extra == {
        "reason": "too_long"
    }
    assert form_for(tmp_path, {"prompt": "x" * 20}, site=site)[2].prompt == "x" * 20


def test_a_restricted_model_takes_only_the_clients_two_instructions(tmp_path):
    restricted = model(id="pi05_fr3_sp_v1", restricted=True)
    error = refused(tmp_path, {"prompt": "wave at the camera"}, mdl=restricted)
    assert (error.code, error.field) == ("prompt_unknown_for_model", "prompt")
    for text in M.RESTRICTED_PROMPTS:
        assert form_for(tmp_path, {"prompt": text}, mdl=restricted)[2].prompt == text
    # The site lists more instructions for the other models; the client of a
    # two-task specialist refuses those, so the page does too.
    others = [
        t for t in make_site(tmp_path).prompts.known if t not in M.RESTRICTED_PROMPTS
    ]
    assert others, "the sample lists instructions the client does not know"
    for text in others:
        assert refused(tmp_path, {"prompt": text}, mdl=restricted).code == (
            "prompt_unknown_for_model"
        )


def test_the_restricted_instructions_are_the_clients_tasks():
    assert M.RESTRICTED_PROMPTS == (
        "pick screws of same size into the empty slot of screw box",
        "stack the plates of same color together",
    )
    # (TASKS of examples/fr3_local/run_robotiq_client.py in the openpi checkout,
    # which lies outside this repository: copied, and named in the setup docs.)


def test_the_unknown_instruction_rule_matches_the_client_normalisation(tmp_path):
    restricted = model(id="pi05_fr3_sp_v1", restricted=True)
    for text in (
        "stack_the_plates_of_same_color_together",
        "stack the plates of same color together ",
        "pick_screws_of_same_size_into_the_empty_slot_of_screw_box",
    ):
        assert form_for(tmp_path, {"prompt": text}, mdl=restricted)[2]
    assert refused(tmp_path, {"prompt": "Stack The Plates"}, mdl=restricted).code == (
        "prompt_unknown_for_model"
    )


def test_an_unrestricted_model_takes_any_clean_instruction(tmp_path):
    assert (
        form_for(tmp_path, {"prompt": "wave at the camera"})[2].prompt
        == "wave at the camera"
    )


def test_the_restricted_rule_holds_even_if_the_site_allows_unknown_prompts_in_the_client(
    tmp_path,
):
    site = make_site(tmp_path, safety={"allow_unknown_prompt": True})
    restricted = model(id="pi05_fr3_sp_v1", restricted=True)
    error = refused(tmp_path, {"prompt": "wave"}, site=site, mdl=restricted)
    assert error.code == "prompt_unknown_for_model"


def test_prompt_problem_gives_the_reason_or_none(tmp_path):
    site, mdl = make_site(tmp_path), model()
    assert C.prompt_problem(PROMPT, site, mdl) is None
    assert C.prompt_problem("a$b", site, mdl) == "forbidden_char"
    restricted = model(id="pi05_fr3_sp_v1", restricted=True)
    assert C.prompt_problem("wave", site, restricted) == "unknown_for_model"
    assert C.prompt_problem(PROMPT, site, restricted) == "unknown_for_model"
    assert C.prompt_problem(M.RESTRICTED_PROMPTS[1], site, restricted) is None


# --- what the form cannot touch --------------------------------------------------------------------

LOCKED = [
    "max_xy",
    "max_step_m",
    "max_step_rad",
    "rx_range",
    "ry_range",
    "rz_range",
    "binarize_gripper",
    "require_matching_server",
    "allow_unknown_prompt",
    "home_duration_s",
    "home_pose",
    "levi_mode",
    "remote_host",
    "remote_port",
    "view_camera_id",
    "wrist_camera_id",
    "franka_server_url",
    "rollout_root",
    "new",
    "step_by_step",
    "max-xy",
    "--max-xy",
    "levi-mode",
    "unknown",
]


@pytest.mark.parametrize("name", LOCKED)
def test_no_fixed_flag_is_accepted_from_the_form(tmp_path, name):
    for value in (0.5, "on", True, [1, 2], None):
        error = refused(tmp_path, {name: value})
        assert (error.code, error.field) == ("unknown_field", name)


def test_the_form_has_exactly_the_documented_fields():
    import dataclasses

    assert [f.name for f in dataclasses.fields(C.Form)] == [
        "model_id",
        "prompt",
        "max_steps",
        "eval_num",
        "min_z",
        "rtc",
        "rtc_horizon",
        "rollout_group",
        "note",
        "control_hz",
        "inference_mode",
        "vlash_overlap_steps",
        "chunk_accel",
        "chunk_accel_rule",
        "chunk_accel_lambda",
        "chunk_accel_alpha",
        "chunk_accel_first_close_cap",
    ]


def test_the_flags_of_the_form_are_a_closed_list():
    from_form = {flag for flag, _, source in C.FLAGS if source == "form"}
    assert from_form == {
        "--prompt",
        "--max-timesteps",
        "--control-hz",
        "--eval-num",
        "--min-z",
        "--rtc",
        "--rtc-execute-horizon",
        "--vlash-overlap-steps",
        "--open-loop-horizon",
        "--accel-rule",
        "--phase-mode",
        "--phase-lambda-max",
        "--phase-alpha",
        "--phase-first-close-cap",
        "--rollout-group",
        "--eval-note",
    }
    assert {flag for flag, _, source in C.FLAGS if source == "const"} == {
        "--levi-mode",
        "--new",
        "--step-by-step",
    }


def test_the_fixed_flags_follow_the_site_alone(tmp_path):
    site = make_site(
        tmp_path,
        safety={"max_xy": 0.5, "binarize_gripper": False, "rx_range": [1.0, 3.0]},
        home={"duration_s": 4.5},
    )
    argv = rendered(tmp_path, site=site).argv
    assert "--max-xy=0.5" in argv and "--no-binarize-gripper" in argv
    assert argv[argv.index("--rx-range") : argv.index("--rx-range") + 3] == [
        "--rx-range",
        "1.0",
        "3.0",
    ]
    assert "--home-duration-s=4.5" in argv


def test_the_connection_comes_from_the_site(tmp_path):
    site = make_site(
        tmp_path,
        server={
            "port": 8123,
            "remote_host": "10.0.0.2",
            "robot_server_url": "http://10.0.0.2:5000/",
        },
        cameras={"view": "111111111", "wrist": "222222222"},
    )
    argv = rendered(tmp_path, site=site).argv
    for token in (
        "--remote-host=10.0.0.2",
        "--remote-port=8123",
        "--view-camera-id=111111111",
        "--wrist-camera-id=222222222",
        "--franka-server-url=http://10.0.0.2:5000/",
    ):
        assert token in argv


def test_the_unattended_mode_cannot_be_asked_for(tmp_path):
    argv = rendered(tmp_path).argv
    assert [t for t in argv if t.startswith("--levi-mode")] == ["--levi-mode=off"]
    assert refused(tmp_path, {"levi_mode": "on"}).code == "unknown_field"


def test_the_client_is_always_started_in_the_new_run_manual_stepping_off_form(tmp_path):
    argv = rendered(tmp_path).argv
    assert argv.count("--new") == 1 and argv.count("--no-step-by-step") == 1


def test_the_rollout_root_is_the_sites(tmp_path):
    assert f"--rollout-root={tmp_path / 'rollouts'}" in rendered(tmp_path).argv


def test_the_model_must_be_the_one_in_the_body(tmp_path):
    site, mdl = make_site(tmp_path), model()
    error = None
    with pytest.raises(C.FormError) as caught:
        C.validate(site, mdl, {"model_id": "other", "prompt": PROMPT})
    error = caught.value
    assert (error.code, error.field) == ("model_unknown", "model_id")
    assert (
        C.validate(site, mdl, {"model_id": mdl.id, "prompt": PROMPT}).model_id == mdl.id
    )


# --- warnings -----------------------------------------------------------------------------------------


def codes(preview):
    return [w["code"] for w in preview.warnings]


def test_the_default_form_warns_about_nothing(tmp_path):
    # Owner 2026-11-11: min z 0.025 is the default, and an instruction without a
    # measured floor (the default one) is not compared with the plates floor any more.
    assert codes(rendered(tmp_path)) == []


def test_an_unverified_model_is_warned_about(tmp_path):
    preview = rendered(tmp_path, mdl=model(verified=False))
    assert "unverified_model" in codes(preview)


@pytest.mark.parametrize("horizon,warned", [(6, False), (7, False), (8, True)])
def test_a_small_rtc_margin_is_warned_about(tmp_path, horizon, warned):
    preview = rendered(tmp_path, {"rtc_horizon": horizon})
    assert ("rtc_margin_low" in codes(preview)) is warned


def test_the_margin_warning_is_for_rtc_only(tmp_path):
    assert "rtc_margin_low" not in codes(
        rendered(tmp_path, {"rtc": False, "rtc_horizon": 10})
    )


@pytest.mark.parametrize("min_z", [0.025, 0.05, 0.05325, 0.06])
def test_an_instruction_without_a_measured_floor_is_never_warned_about(tmp_path, min_z):
    assert "min_z_below_task_table" not in codes(rendered(tmp_path, {"min_z": min_z}))


SCREWS, PLATES = M.RESTRICTED_PROMPTS


# --- the floor of a task (RIG-08) -------------------------------------------------------------
#
# The client lets an explicit --min-z beat its own table (run_robotiq_client.py
# apply_task_min_z), and this command always has one, so the form holds the
# table itself: it starts at the task's floor and refuses a lower value. (It is
# not a warning any more: a form below the floor never reaches the preview.)

TASK_FLOORS = [(SCREWS, 0.075), (PLATES, 0.05325)]


def test_the_measured_floors_are_one_table_for_the_form_and_the_run():
    from levi.marvel0 import run

    assert C.TASK_TABLE_MIN_Z == {SCREWS: 0.075, PLATES: 0.05325}
    for prompt, floor in TASK_FLOORS:
        assert C.task_floor(prompt) == run.task_floor(prompt) == floor
    assert C.task_floor(PROMPT) is None and run.task_floor(PROMPT) is None


@pytest.mark.parametrize("prompt,floor", TASK_FLOORS)
def test_the_default_min_z_is_the_floor_of_the_task(tmp_path, prompt, floor):
    # the sample site's default (0.025) is below both floors
    _, _, form = form_for(tmp_path, {"prompt": prompt})
    assert form.min_z == floor
    preview = rendered(tmp_path, {"prompt": prompt})
    assert f"--min-z={floor}" in preview.argv
    assert "min_z_below_task_table" not in codes(preview)


def test_a_site_default_above_the_floor_of_the_task_is_kept(tmp_path):
    site = make_site(tmp_path, safety={"min_z_default": 0.08})
    for prompt, _ in TASK_FLOORS:
        assert form_for(tmp_path, {"prompt": prompt}, site=site)[2].min_z == 0.08


def test_an_instruction_without_a_measured_floor_keeps_the_site_default(tmp_path):
    # neither a refusal nor a raised default nor a warning: the site floor is its floor
    assert form_for(tmp_path)[2].min_z == 0.025
    assert form_for(tmp_path, {"min_z": 0.025})[2].min_z == 0.025
    assert codes(rendered(tmp_path)) == []


@pytest.mark.parametrize("prompt,floor", TASK_FLOORS)
def test_an_explicit_min_z_below_the_floor_of_the_task_is_refused(
    tmp_path, prompt, floor
):
    # the site floor, a number between, and just under the floor of the task
    for value in (0.025, 0.03, float(C.marvel0_site.number(floor - 0.001))):
        error = refused(tmp_path, {"prompt": prompt, "min_z": value})
        assert (error.code, error.field) == ("min_z_below_task_table", "min_z")
        assert error.extra == {"floor": floor, "min_z": C.marvel0_site.number(value)}
        assert error.message


def test_the_floor_of_the_task_follows_the_client_normalisation(tmp_path):
    error = refused(
        tmp_path,
        {
            "prompt": "pick_screws_of_same_size_into_the_empty_slot_of_screw_box",
            "min_z": 0.06,
        },
    )
    assert (error.code, error.extra["floor"]) == ("min_z_below_task_table", 0.075)


def test_the_site_floor_is_named_before_the_floor_of_the_task(tmp_path):
    assert refused(tmp_path, {"prompt": SCREWS, "min_z": 0.01}).code == (
        "min_z_below_floor"
    )


@pytest.mark.parametrize("prompt,floor", TASK_FLOORS)
@pytest.mark.parametrize("above", [0.0, 0.01, 0.1])
def test_an_explicit_min_z_at_or_above_the_floor_of_the_task_is_taken(
    tmp_path, prompt, floor, above
):
    value = float(C.marvel0_site.number(floor + above))
    preview = rendered(tmp_path, {"prompt": prompt, "min_z": value})
    assert f"--min-z={C.marvel0_site.number(value)}" in preview.argv
    assert "min_z_below_task_table" not in codes(preview)


def test_the_self_check_refuses_a_command_below_the_floor_of_the_task(tmp_path):
    site = make_site(tmp_path)
    argv = rendered(tmp_path, {"prompt": SCREWS}).argv
    C.verify_argv(argv, site, False)
    low = ["--min-z=0.06" if t.startswith("--min-z=") else t for t in argv]
    with pytest.raises(C.SelfCheckError, match="min_z_below_task_table"):
        C.verify_argv(low, site, False)


def test_every_warning_has_a_code_and_a_text_without_a_path(tmp_path):
    preview = rendered(
        tmp_path,
        {"rtc_horizon": 8, "prompt": SCREWS},
        mdl=model(verified=False),
    )
    assert set(codes(preview)) == {"unverified_model", "rtc_margin_low"}
    for warning in preview.warnings:
        assert set(warning) == {"code", "text"} and warning["text"]
        assert "/" not in warning["text"]


def test_the_hands_sentence_says_this_preview_starts_nothing():
    assert C.HANDS == (
        "Keep a hand on the physical e-stop. This preview starts nothing: the arm "
        "stack and the client have their own start buttons, each with its own confirmation."
    )


# --- the self-check ------------------------------------------------------------------------------------


def good(tmp_path):
    site = make_site(tmp_path)
    return site, list(rendered(tmp_path).argv)


def test_a_rendered_command_passes_its_own_check(tmp_path):
    site, argv = good(tmp_path)
    C.verify_argv(argv, site, False)
    off = rendered(tmp_path, {"rtc": False}).argv
    C.verify_argv(off, site, False)


def test_the_self_check_holds_a_restricted_model_to_the_known_instructions(tmp_path):
    site = make_site(tmp_path)
    restricted = model(id="pi05_fr3_sp_v1", restricted=True)
    # A hand-made form skips validate(); render still refuses to print it.
    form = C.Form(
        restricted.id, "wave at the camera", 500, 5, 0.06, True, 6, "group", "note"
    )
    with pytest.raises(C.SelfCheckError, match="prompt_unknown_for_model"):
        C.render(site, restricted, form)
    good_form = C.Form(restricted.id, SCREWS, 500, 5, 0.075, True, 6, "group", "note")
    argv = C.render(site, restricted, good_form).argv
    C.verify_argv(argv, site, True)
    # The same words on a model that takes any instruction are fine.
    other = C.Form(
        "pi05_fr3_all_step49999",
        "wave at the camera",
        500,
        5,
        0.06,
        True,
        6,
        "group",
        "note",
    )
    assert C.render(site, model(), other).argv


def broken(argv, edit):
    out = list(argv)
    edit(out)
    return out


def swap(old, new):
    def edit(argv):
        argv[argv.index(old)] = new

    return edit


CHECKS = [
    ("a second min-z", lambda a: a.append("--min-z=0.5")),
    ("an unknown flag", lambda a: a.append("--dangerous")),
    ("a positional", lambda a: a.append("extra")),
    ("an empty value", swap("--eval-num=5", "--eval-num=")),
    ("a value flag without a value", swap("--eval-num=5", "--eval-num")),
    ("a tuple with one number missing", lambda a: a.pop(a.index("--rx-range") + 1)),
    ("a tuple with a word", swap("4.03", "x")),
    ("a tuple with a flag inside", swap("4.03", "--new")),
    ("a changed safety limit", swap("--max-xy=0.85", "--max-xy=5")),
    ("a changed safety range", swap("0.96", "9")),
    ("a safety switch turned off", swap("--binarize-gripper", "--no-binarize-gripper")),
    (
        "unknown prompts allowed",
        swap("--no-allow-unknown-prompt", "--allow-unknown-prompt"),
    ),
    ("the unattended mode", swap("--levi-mode=off", "--levi-mode=on")),
    ("the mode flag in two words", swap("--levi-mode=off", "--levi-mode")),
    ("step by step turned on", swap("--no-step-by-step", "--step-by-step")),
    ("a missing flag", lambda a: a.remove("--new")),
    ("a missing min-z", lambda a: a.remove("--min-z=0.025")),
    ("a min-z under the floor", swap("--min-z=0.025", "--min-z=0.01")),
    ("a min-z of zero", swap("--min-z=0.025", "--min-z=0")),
    ("a min-z at the home height", swap("--min-z=0.025", "--min-z=0.235951")),
    ("a min-z that is not a number", swap("--min-z=0.025", "--min-z=low")),
    (
        "a rollout root elsewhere",
        lambda a: a.__setitem__(-3, "--rollout-root=/tmp/elsewhere"),
    ),
    (
        "a bad rollout group",
        swap("--rollout-group=pi05_fr3_all_step49999_rtc_demo", "--rollout-group=../x"),
    ),
    ("steps above the cap", swap("--max-timesteps=500", "--max-timesteps=3001")),
    ("an episode count above the cap", swap("--eval-num=5", "--eval-num=51")),
    (
        "an rtc horizon above the cap",
        swap("--rtc-execute-horizon=6", "--rtc-execute-horizon=9"),
    ),
    ("rtc without a horizon", lambda a: a.remove("--rtc-execute-horizon=6")),
    ("a horizon without rtc", lambda a: a.remove("--rtc")),
    ("rtc and open loop together", lambda a: a.insert(-3, "--open-loop-horizon=6")),
    ("another host", swap("--remote-host=127.0.0.1", "--remote-host=10.9.9.9")),
    ("another port", swap("--remote-port=8000", "--remote-port=8001")),
    ("a changed camera", swap("--view-camera-id=262622274256", "--view-camera-id=1")),
    (
        "a changed robot url",
        swap(
            "--franka-server-url=http://127.0.0.1:5000/",
            "--franka-server-url=http://x/",
        ),
    ),
    ("a changed home pose", swap("0.481902", "0.5")),
    ("a prompt with a quote", swap(f"--prompt={PROMPT}", "--prompt=pick 'it'")),
    ("a prompt starting with a dash", swap(f"--prompt={PROMPT}", "--prompt=-x")),
    ("a note with a dollar", lambda a: a.__setitem__(-1, "--eval-note=a$b")),
    ("a changed prefix", lambda a: a.__setitem__(0, "sudo")),
    ("a missing environment guard", lambda a: a.pop(1)),
    ("a shortened prefix", lambda a: a.__delitem__(slice(0, 11))),
]


# What the self-check says for each break; every other one "differs".
SAYS = {
    "a second min-z": "appears twice",
    "an unknown flag": "unknown flag",
    "a positional": "unknown flag",
    "the mode flag in two words": "has no value",
    "an empty value": "has no value",
    "a value flag without a value": "has no value",
    "a tuple with one number missing": "needs 2 numbers",
    "a tuple with a word": "needs 2 numbers",
    "a tuple with a flag inside": "needs 2 numbers",
    "a missing min-z": "missing or malformed",
    "rtc without a horizon": "missing or malformed",
    "a horizon without rtc": "missing or malformed",
    "a min-z that is not a number": "missing or malformed",
    "a min-z under the floor": "min_z_below_floor",
    "a min-z of zero": "min_z_not_positive",
    "a min-z at the home height": "min_z_above_home",
    "steps above the cap": "max_steps_out_of_range",
    "an episode count above the cap": "eval_num_out_of_range",
    "an rtc horizon above the cap": "rtc_horizon_out_of_range",
    "a bad rollout group": "rollout_group_invalid",
    "a prompt with a quote": "prompt_invalid",
    "a prompt starting with a dash": "prompt_invalid",
    "a note with a dollar": "note_invalid",
    "a changed prefix": "fixed prefix",
    "a missing environment guard": "fixed prefix",
    "a shortened prefix": "fixed prefix",
}


@pytest.mark.parametrize("edit", [c[1] for c in CHECKS], ids=[c[0] for c in CHECKS])
def test_the_self_check_refuses_a_broken_command(tmp_path, edit, request):
    name = request.node.callspec.id
    site, argv = good(tmp_path)
    with pytest.raises(C.SelfCheckError, match=SAYS.get(name, "differs from what")):
        C.verify_argv(broken(argv, edit), site, False)


def test_the_self_check_is_what_render_ends_with(tmp_path, monkeypatch):
    site, mdl, form = form_for(tmp_path)
    calls = []
    monkeypatch.setattr(
        C, "verify_argv", lambda argv, s, r, a: calls.append((list(argv), s, r, a))
    )
    preview = C.render(site, mdl, form)
    assert calls == [(preview.argv, site, mdl.restricted, C.NO_ARM)]
    # (what the arm controller asks of the form, when it asks, is checked against too)
    preview = C.render(site, mdl, form, C.Arm(alpha=0.005))
    assert calls[-1] == (preview.argv, site, mdl.restricted, C.Arm(alpha=0.005))


def test_render_refuses_a_form_for_another_model(tmp_path):
    site, _, form = form_for(tmp_path)
    with pytest.raises(ValueError):
        C.render(site, model(id="other"), form)


def test_quote_is_shlex_quote():
    assert C.quote("a b") == "'a b'" and C.quote("--x=1") == "--x=1"


# --- purity ------------------------------------------------------------------------------------------------


def test_the_renderer_imports_no_process_socket_or_file_module():
    tree = ast.parse((ROOT / "levi/marvel0/command.py").read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(
                (node.module or "").split(".")[0] if not node.level else "relative"
            )
    assert imported <= {
        "decimal",  # pure arithmetic: scaled_cap rounds down in decimal (INV-15)
        "math",
        "re",
        "shlex",
        "dataclasses",
        "relative",
        "__future__",
    }, imported
    calls = {
        n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert not calls & {"open", "exec", "eval", "compile", "__import__", "input"}


def test_the_preview_holds_a_path_only_where_the_text_to_copy_needs_one(tmp_path):
    preview = rendered(tmp_path)
    assert str(tmp_path) not in json.dumps(preview.warnings)
    assert str(tmp_path) not in json.dumps(preview.env)
    pattern = re.compile(r"(?<![\w.:-])/(?:[A-Za-z0-9_.~+@%=,-]+/)+")
    assert not pattern.search(json.dumps(preview.warnings))
    assert str(tmp_path / "openpi") in preview.command


def test_the_prefix_is_the_aeri_form():
    assert C.PREFIX == [
        "env",
        "-u",
        "VIRTUAL_ENV",
        "no_proxy=localhost,127.0.0.1,::1",
        "uv",
        "run",
        "--no-sync",
        "--with",
        "pyrealsense2==2.55.1.6486",
        "python",
        SCRIPT,
    ]


@pytest.mark.parametrize(
    "mode,rtc", [("plain", False), ("rtc", True), ("vlash", False)]
)
def test_explicit_inference_modes_and_legacy(tmp_path, mode, rtc):
    site, mdl, form = form_for(tmp_path, {"inference_mode": mode, "rtc": rtc})
    assert form.inference_mode == mode and form.rtc is rtc
    preview = C.render(site, mdl, form)
    C.verify_argv(preview.argv, site, mdl.restricted)
    if mode == "vlash":
        assert preview.argv[len(C.PREFIX) - 1] == "lab/vlash/run_collect_vlash.py"
        assert "--vlash-overlap-steps=2" in preview.argv
        assert not any(
            a.startswith(("--rtc", "--open-loop-horizon")) for a in preview.argv
        )
        assert form.rollout_group.endswith("_vlash_demo")
        assert "vlash experimental" in form.note
        assert preview.control["inference_mode"] == "vlash"
    else:
        assert preview.argv[len(C.PREFIX) - 1] == C.SCRIPT
        assert not any(a.startswith("--vlash") for a in preview.argv)
    assert form_for(tmp_path, {"rtc": rtc})[2].inference_mode == (
        "rtc" if rtc else "plain"
    )


@pytest.mark.parametrize("mode,rtc", [("plain", True), ("rtc", False), ("vlash", True)])
def test_modes_refuse_conflicting_rtc(tmp_path, mode, rtc):
    assert (
        refused(tmp_path, {"inference_mode": mode, "rtc": rtc}).code
        == "inference_mode_conflict"
    )


@pytest.mark.parametrize("overlap", [0, -1, 10, 11, True, 2.5, "2"])
def test_vlash_overlap_is_strictly_inside_chunk(tmp_path, overlap):
    assert (
        refused(
            tmp_path, {"inference_mode": "vlash", "vlash_overlap_steps": overlap}
        ).code
        == "vlash_overlap_out_of_range"
    )


def test_vlash_refuses_unaudited_state_space(tmp_path):
    assert (
        refused(
            tmp_path, {"inference_mode": "vlash"}, mdl=model(config="pi05_fr3_all")
        ).code
        == "vlash_model_incompatible"
    )
    assert (
        refused(tmp_path, {"rtc": False, "vlash_overlap_steps": 2}).code
        == "vlash_overlap_not_allowed"
    )


def test_vlash_argv_cannot_be_relabelled_plain_or_rtc(tmp_path):
    site, mdl, form = form_for(tmp_path, {"inference_mode": "vlash"})
    argv = C.render(site, mdl, form).argv
    for modified in (
        argv + ["--rtc"],
        [C.SCRIPT if x == "lab/vlash/run_collect_vlash.py" else x for x in argv],
    ):
        with pytest.raises(C.SelfCheckError):
            C.verify_argv(modified, site, mdl.restricted)


def test_vlash_matching_distinguishes_plain_and_overlap(tmp_path):
    from levi.marvel0.inference_mode import matches

    _, _, form = form_for(tmp_path, {"inference_mode": "vlash"})
    served = {"model_id": form.model_id, "rtc": False}
    assert not matches(served, form)
    served.update(inference_mode="vlash", vlash_overlap_steps=2)
    assert matches(served, form)
    assert not matches({**served, "vlash_overlap_steps": 3}, form)
    assert not matches({**served, "rtc": True}, form)


def test_aeri_closed_schema_refuses_manual_vlash_fields():
    from pydantic import ValidationError

    from levi.marvel0.aeri_api import PrepareBody

    with pytest.raises(ValidationError) as exc:
        PrepareBody.model_validate(
            {
                "request_id": "vlash-aeri",
                "mode": "external",
                "task": "eggplant",
                "rounds": 1,
                "steps": 5,
                "start_home": False,
                "confirm": "prepare",
                "inference_mode": "vlash",
            }
        )
    assert any(
        e["type"] == "extra_forbidden" and e["loc"] == ("inference_mode",)
        for e in exc.value.errors()
    )


# ---- in-chunk acceleration (integrations/chunk_accel) ----


def test_chunk_accel_renders_its_client_over_plain_inference(tmp_path):
    from levi.marvel0.inference_mode import CHUNK_ACCEL_CLIENT

    site, mdl, form = form_for(tmp_path, {"chunk_accel": True})
    preview = C.render(site, mdl, form)
    assert form.chunk_accel and form.inference_mode == "plain"
    assert preview.argv[len(C.PREFIX) - 1] == CHUNK_ACCEL_CLIENT
    assert "--rtc" not in preview.argv
    assert any(t.startswith("--open-loop-horizon=") for t in preview.argv)
    assert form.rollout_group == f"{mdl.id}_accel_demo"
    assert preview.control["chunk_accel"]["enabled"] is True
    assert "chunk_accel_experimental" in [w["code"] for w in preview.warnings]
    # the rest of the command is the plain one
    _, _, plain = form_for(
        tmp_path, {"rtc": False, "rollout_group": form.rollout_group, "note": form.note}
    )
    base = C.render(site, mdl, plain).argv
    assert preview.argv[len(C.PREFIX) :] == base[len(C.PREFIX) :]


def test_chunk_accel_is_off_by_default_and_none_means_off(tmp_path):
    for body in ({}, {"chunk_accel": None}, {"chunk_accel": False}):
        site, mdl, form = form_for(tmp_path, body)
        assert form.chunk_accel is False
        assert C.render(site, mdl, form).control["chunk_accel"] is None


@pytest.mark.parametrize(
    "body", [{"rtc": True}, {"inference_mode": "rtc"}, {"inference_mode": "vlash"}]
)
def test_chunk_accel_requires_plain_inference(tmp_path, body):
    err = refused(tmp_path, {**body, "chunk_accel": True})
    assert (err.code, err.field) == ("chunk_accel_requires_plain", "chunk_accel")


@pytest.mark.parametrize("value", [1, "true", 0.0])
def test_chunk_accel_must_be_a_bool(tmp_path, value):
    err = refused(tmp_path, {"chunk_accel": value})
    assert (err.code, err.field) == ("invalid_type", "chunk_accel")


def test_chunk_accel_argv_cannot_be_relabelled(tmp_path):
    from levi.marvel0.inference_mode import CHUNK_ACCEL_CLIENT

    site, mdl, form = form_for(tmp_path, {"chunk_accel": True})
    argv = C.render(site, mdl, form).argv
    C.verify_argv(argv, site, mdl.restricted)
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(argv + ["--rtc"], site, mdl.restricted)
    # the same flags with the ordinary client are an ordinary plain command (the stricter one)
    C.verify_argv(
        [C.SCRIPT if x == CHUNK_ACCEL_CLIENT else x for x in argv], site, mdl.restricted
    )
    # an RTC command cannot be given the accelerated client either
    _, _, rtc = form_for(tmp_path, {"rtc": True})
    rtc_argv = C.render(site, mdl, rtc).argv
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(
            [CHUNK_ACCEL_CLIENT if x == C.SCRIPT else x for x in rtc_argv],
            site,
            mdl.restricted,
        )


def test_chunk_accel_needs_a_binarized_gripper(tmp_path):
    # final review 2026-10-31: the page accepted it, and the accelerated client then refused to start
    site = make_site(tmp_path, safety={"binarize_gripper": False})
    err = refused(tmp_path, {"chunk_accel": True}, site=site)
    assert (err.code, err.field) == (
        "chunk_accel_requires_binarized_gripper",
        "chunk_accel",
    )
    C.validate(site, model(), {"prompt": PROMPT})  # without the switch the site is fine


@pytest.mark.parametrize("hz", [5, 20, 25, 50])
def test_chunk_accel_runs_at_10hz_only(tmp_path, hz):
    err = refused(tmp_path, {"chunk_accel": True, "control_hz": hz})
    assert (err.code, err.field) == ("chunk_accel_requires_10hz", "chunk_accel")


# ---- in-chunk acceleration, rule v2 ----


def test_chunk_accel_rule_v1_is_the_default_and_writes_nothing(tmp_path):
    # every v1 command is the one the switch always made: no --accel-rule, the same group and note
    site, mdl, on = form_for(tmp_path, {"chunk_accel": True})
    for body in ({"chunk_accel_rule": None}, {"chunk_accel_rule": "v1"}):
        _, _, form = form_for(tmp_path, {"chunk_accel": True, **body})
        assert form.chunk_accel_rule == "v1"
        assert C.render(site, mdl, form).argv == C.render(site, mdl, on).argv
    preview = C.render(site, mdl, on)
    assert on.chunk_accel_rule == "v1"
    assert not any(t.startswith("--accel-rule") for t in preview.argv)
    assert on.rollout_group == f"{mdl.id}_accel_demo"
    assert on.note == f"marvel0 page: {mdl.id} chunk accel experimental horizon=6"
    assert preview.control["chunk_accel"]["rule"] == "v1"
    assert "chunk_accel_rule_v2" not in [w["code"] for w in preview.warnings]
    # without the switch v1 is what every form has, and nothing changes either
    _, _, plain = form_for(tmp_path, {"rtc": False})
    _, _, plain_v1 = form_for(tmp_path, {"rtc": False, "chunk_accel_rule": "v1"})
    assert plain.chunk_accel_rule == plain_v1.chunk_accel_rule == "v1"
    assert C.render(site, mdl, plain_v1).argv == C.render(site, mdl, plain).argv


def test_chunk_accel_rule_v2_renders_its_flag_group_note_and_warning(tmp_path):
    from levi.marvel0.inference_mode import CHUNK_ACCEL_CLIENT

    site, mdl, form = form_for(
        tmp_path, {"chunk_accel": True, "chunk_accel_rule": "v2"}
    )
    preview = C.render(site, mdl, form)
    assert form.chunk_accel and form.chunk_accel_rule == "v2"
    assert preview.argv[len(C.PREFIX) - 1] == CHUNK_ACCEL_CLIENT
    assert [t for t in preview.argv if t.startswith("--accel-rule")] == [
        "--accel-rule=v2"
    ]
    assert "--accel-rule=v2" in preview.command
    assert form.rollout_group == f"{mdl.id}_accel_v2_demo"
    assert (
        form.note
        == f"marvel0 page: {mdl.id} chunk accel experimental rule=v2 horizon=6"
    )
    assert preview.control["chunk_accel"] == {
        "enabled": True,
        "experimental": True,
        "speed_m_s": 0.25,
        "tau_s": 0.2,
        "rule": "v2",
    }
    codes = [w["code"] for w in preview.warnings]
    assert "chunk_accel_experimental" in codes and "chunk_accel_rule_v2" in codes
    # the rest of the command is v1's, with the same group and note
    _, _, v1 = form_for(
        tmp_path,
        {"chunk_accel": True, "rollout_group": form.rollout_group, "note": form.note},
    )
    base = C.render(site, mdl, v1).argv
    assert [t for t in preview.argv if t != "--accel-rule=v2"] == base


def test_chunk_accel_rule_v2_round_trips_through_verify_argv(tmp_path):
    site, mdl, form = form_for(
        tmp_path, {"chunk_accel": True, "chunk_accel_rule": "v2"}
    )
    argv = C.render(site, mdl, form).argv
    C.verify_argv(
        argv, site, mdl.restricted
    )  # read back as rule v2 and rendered again the same


def test_chunk_accel_rule_v2_needs_the_switch(tmp_path):
    for body in ({}, {"chunk_accel": False}, {"chunk_accel": None}, {"rtc": False}):
        err = refused(tmp_path, {**body, "chunk_accel_rule": "v2"})
        assert (err.code, err.field) == (
            "chunk_accel_rule_needs_switch",
            "chunk_accel_rule",
        )


@pytest.mark.parametrize("value", ["v4", "V2", "V3", "", "2", "v2 ", "v3 "])
def test_chunk_accel_rule_must_be_v1_v2_or_v3(tmp_path, value):
    err = refused(tmp_path, {"chunk_accel": True, "chunk_accel_rule": value})
    assert (err.code, err.field) == ("chunk_accel_rule_invalid", "chunk_accel_rule")


@pytest.mark.parametrize("value", [2, True, ["v2"]])
def test_chunk_accel_rule_must_be_text(tmp_path, value):
    err = refused(tmp_path, {"chunk_accel": True, "chunk_accel_rule": value})
    assert (err.code, err.field) == ("invalid_type", "chunk_accel_rule")


def test_chunk_accel_rule_argv_cannot_be_relabelled(tmp_path):
    from levi.marvel0.inference_mode import CHUNK_ACCEL_CLIENT

    site, mdl, form = form_for(
        tmp_path, {"chunk_accel": True, "chunk_accel_rule": "v2"}
    )
    argv = C.render(site, mdl, form).argv
    at = argv.index("--accel-rule=v2")
    # another value, the default written out, or a second token instead of =value
    for token in (
        ["--accel-rule=v1"],
        ["--accel-rule=v3"],
        ["--accel-rule"],
        ["--accel-rule", "v2"],
    ):
        with pytest.raises(C.SelfCheckError):
            C.verify_argv(argv[:at] + token + argv[at + 1 :], site, mdl.restricted)
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(argv + ["--accel-rule=v2"], site, mdl.restricted)
    # the flag with the ordinary client
    with pytest.raises(C.SelfCheckError, match="accelerated client"):
        C.verify_argv(
            [C.SCRIPT if x == CHUNK_ACCEL_CLIENT else x for x in argv],
            site,
            mdl.restricted,
        )
    # and added to an ordinary plain command
    _, _, plain = form_for(tmp_path, {"rtc": False})
    plain_argv = C.render(site, mdl, plain).argv
    with pytest.raises(C.SelfCheckError, match="accelerated client"):
        C.verify_argv(plain_argv + ["--accel-rule=v2"], site, mdl.restricted)
    # a v1 command given the flag is not a v2 command (its group and note are v1's)
    _, _, v1 = form_for(tmp_path, {"chunk_accel": True})
    v1_argv = C.render(site, mdl, v1).argv
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(v1_argv + ["--accel-rule=v2"], site, mdl.restricted)


# ---- in-chunk acceleration, rule v3 (the phase clock) ----

ARGV_GOLDENS = Path(__file__).parent / "fixtures" / "chunk_accel_argv.json"


def v3(**body):
    return {"chunk_accel": True, "chunk_accel_rule": "v3", **body}


def phase_flags(argv):
    return [t for t in argv if t.startswith("--phase-")]


def test_the_v1_and_v2_commands_are_byte_identical_to_before_rule_v3(tmp_path):
    # The goldens were captured from the code before rule v3 existed: adding a rule must not move a byte of the other two.
    gold = json.loads(ARGV_GOLDENS.read_text())
    root = str(tmp_path)
    for name, body in (
        ("v1", {"chunk_accel": True}),
        ("v2", {"chunk_accel": True, "chunk_accel_rule": "v2"}),
    ):
        preview = rendered(tmp_path, body)
        assert preview.argv == [
            t.replace("{root}", root) for t in gold[name]["argv"]
        ], name
        assert preview.command == gold[name]["command"].replace("{root}", root), name
        assert not phase_flags(preview.argv), name


@pytest.mark.parametrize(
    "mode,extra",
    [("plain", {}), ("rtc", {}), ("vlash", {"vlash_overlap_steps": 2})],
)
def test_the_v3_command_of_each_mode_is_the_golden_one(tmp_path, mode, extra):
    # The argv contract with lab/chunk_accel/run_collect_phase.py (design section 6).
    gold = json.loads(ARGV_GOLDENS.read_text())[f"v3_{mode}"]
    body = v3(
        inference_mode=mode, chunk_accel_lambda=2.0, chunk_accel_alpha=0.005, **extra
    )
    preview = rendered(tmp_path, body)
    root = str(tmp_path)
    assert preview.argv == [t.replace("{root}", root) for t in gold["argv"]]
    assert preview.command == gold["command"].replace("{root}", root)


@pytest.mark.parametrize("mode", ["plain", "rtc", "vlash"])
def test_the_v3_client_is_one_entry_point_for_all_three_modes(tmp_path, mode):
    from levi.marvel0.inference_mode import (
        CHUNK_ACCEL_PHASE_CLIENT,
        CHUNK_ACCEL_V3_ALPHA_DEFAULT,
        CHUNK_ACCEL_V3_LAMBDA_DEFAULT,
    )

    site, mdl, form = form_for(tmp_path, v3(inference_mode=mode))
    preview = C.render(site, mdl, form)
    argv = preview.argv
    # before the VLASH branch: the VLASH mode has no client of its own once rule v3 is on
    assert argv[len(C.PREFIX) - 1] == CHUNK_ACCEL_PHASE_CLIENT
    assert (form.chunk_accel, form.chunk_accel_rule) == (True, "v3")
    assert form.inference_mode == mode and form.rtc == (mode == "rtc")
    # empty fields take the page constants
    assert form.chunk_accel_lambda == CHUNK_ACCEL_V3_LAMBDA_DEFAULT
    assert form.chunk_accel_alpha == CHUNK_ACCEL_V3_ALPHA_DEFAULT
    assert phase_flags(argv) == [
        f"--phase-mode={mode}",
        f"--phase-lambda-max={C.marvel0_site.number(CHUNK_ACCEL_V3_LAMBDA_DEFAULT)}",
        f"--phase-alpha={C.marvel0_site.number(CHUNK_ACCEL_V3_ALPHA_DEFAULT)}",
    ]
    assert not any(t.startswith("--accel-rule") for t in argv)
    # the mode's own flags are the ones the plain, RTC and VLASH commands have
    own = {
        "plain": ["--open-loop-horizon=6"],
        "rtc": ["--rtc", "--rtc-execute-horizon=6"],
        "vlash": ["--vlash-overlap-steps=2"],
    }[mode]
    mode_flags = {
        "--rtc",
        "--rtc-execute-horizon",
        "--open-loop-horizon",
        "--vlash-overlap-steps",
    }
    assert [t for t in argv if t.split("=")[0] in mode_flags] == own
    # nothing that guards the arm moves: after the client, every flag but the --phase-* ones is the mode's own command
    same = {
        "inference_mode": mode,
        "rollout_group": form.rollout_group,
        "note": form.note,
    }
    base = C.render(site, mdl, form_for(tmp_path, same)[2]).argv
    rest = [t for t in argv[len(C.PREFIX) :] if not t.startswith("--phase-")]
    assert rest == base[len(C.PREFIX) :]
    C.verify_argv(argv, site, mdl.restricted)


def test_rule_v3_alone_means_rtc_like_the_page_and_v1_v2_alone_mean_plain(tmp_path):
    # review-worthy asymmetry (design section 11): v3 does not force plain, so the page's own default mode stays
    assert form_for(tmp_path, v3())[2].inference_mode == "rtc"
    assert form_for(tmp_path, v3(rtc=False))[2].inference_mode == "plain"
    assert form_for(tmp_path, v3(rtc=True))[2].inference_mode == "rtc"
    assert form_for(tmp_path, {"chunk_accel": True})[2].inference_mode == "plain"
    assert (
        form_for(tmp_path, {"chunk_accel": True, "chunk_accel_rule": "v2"})[
            2
        ].inference_mode
        == "plain"
    )


def test_rule_v3_files_its_runs_apart_per_mode_with_its_own_note(tmp_path):
    mid = "pi05_fr3_all_step49999"
    cases = {
        "plain": (f"{mid}_accel3_demo", "horizon=6"),
        "rtc": (f"{mid}_rtc_accel3_demo", "horizon=6"),
        "vlash": (f"{mid}_vlash_accel3_demo", "overlap=2"),
    }
    for mode, (group, tail) in cases.items():
        form = form_for(
            tmp_path,
            v3(inference_mode=mode, chunk_accel_lambda=2.5, chunk_accel_alpha=0.01),
        )[2]
        assert form.rollout_group == group
        assert form.note == (
            f"marvel0 page: {mid} chunk accel v3 mode={mode} lambda=2.5 alpha=0.01 {tail}"
        )
    # a chosen group or note is kept
    form = form_for(tmp_path, v3(rollout_group="mine", note="my note"))[2]
    assert (form.rollout_group, form.note) == ("mine", "my note")


@pytest.mark.parametrize("value", [2.0, 2.5, 3.0, 2, 3])
def test_the_lambdas_of_the_page_are_accepted(tmp_path, value):
    form = form_for(tmp_path, v3(chunk_accel_lambda=value))[2]
    assert form.chunk_accel_lambda == float(value)
    assert isinstance(form.chunk_accel_lambda, float)
    tokens = phase_flags(rendered(tmp_path, v3(chunk_accel_lambda=value)).argv)
    assert tokens[1] == f"--phase-lambda-max={C.marvel0_site.number(value)}"


@pytest.mark.parametrize("value", [0.005, 0.01])
def test_the_alphas_of_the_page_are_accepted(tmp_path, value):
    form = form_for(tmp_path, v3(chunk_accel_alpha=value))[2]
    assert form.chunk_accel_alpha == value
    tokens = phase_flags(rendered(tmp_path, v3(chunk_accel_alpha=value)).argv)
    assert tokens[2] == f"--phase-alpha={C.marvel0_site.number(value)}"


@pytest.mark.parametrize(
    "value", [1.0, 1.5, 1.75, 2.4, 3.5, 0, -2.0, math.nan, math.inf]
)
def test_a_lambda_the_page_does_not_offer_is_refused(tmp_path, value):
    # 1.0 to 3.0 is valid for the engine; the page offers 2.0 / 2.5 / 3.0 only (1.5 was dropped on 2026-11-02)
    err = refused(tmp_path, v3(chunk_accel_lambda=value))
    assert (err.code, err.field) == ("chunk_accel_lambda_invalid", "chunk_accel_lambda")
    assert err.extra["options"] == [2.0, 2.5, 3.0]


@pytest.mark.parametrize("value", [0.0, 0.007, 0.02, 0.05, 1, -0.005, math.nan])
def test_an_alpha_the_controller_does_not_take_is_refused(tmp_path, value):
    err = refused(tmp_path, v3(chunk_accel_alpha=value))
    assert (err.code, err.field) == ("chunk_accel_alpha_invalid", "chunk_accel_alpha")


@pytest.mark.parametrize("field", ["chunk_accel_lambda", "chunk_accel_alpha"])
@pytest.mark.parametrize("value", ["2.0", True, [2.0], {"x": 1}])
def test_the_v3_numbers_must_be_numbers(tmp_path, field, value):
    err = refused(tmp_path, v3(**{field: value}))
    assert (err.code, err.field) == ("invalid_type", field)


@pytest.mark.parametrize("field", ["chunk_accel_lambda", "chunk_accel_alpha"])
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"chunk_accel": False},
        {"chunk_accel": True},
        {"chunk_accel": True, "chunk_accel_rule": "v1"},
        {"chunk_accel": True, "chunk_accel_rule": "v2"},
    ],
)
def test_the_v3_numbers_belong_to_rule_v3_only(tmp_path, field, body):
    value = 2.0 if field == "chunk_accel_lambda" else 0.005
    err = refused(tmp_path, {**body, field: value})
    assert (err.code, err.field) == ("chunk_accel_v3_field_needs_v3", field)
    # empty (None) is what a saved form of another run carries, and is fine
    form = form_for(tmp_path, {**body, field: None})[2]
    assert (form.chunk_accel_lambda, form.chunk_accel_alpha) == (None, None)


def test_the_forms_of_v1_and_v2_carry_no_v3_numbers(tmp_path):
    for body in (
        {},
        {"rtc": False},
        {"chunk_accel": True},
        {"chunk_accel": True, "chunk_accel_rule": "v2"},
    ):
        form = form_for(tmp_path, body)[2]
        assert (form.chunk_accel_lambda, form.chunk_accel_alpha) == (None, None), body


def test_rule_v3_needs_the_switch(tmp_path):
    for body in ({}, {"chunk_accel": False}, {"chunk_accel": None}, {"rtc": False}):
        err = refused(tmp_path, {**body, "chunk_accel_rule": "v3"})
        assert (err.code, err.field) == (
            "chunk_accel_rule_needs_switch",
            "chunk_accel_rule",
        )


@pytest.mark.parametrize("mode", ["rtc", "vlash"])
def test_v1_and_v2_still_run_with_plain_inference_only(tmp_path, mode):
    # RELAXED E12 is for rule v3; the other two keep the old refusal, with every way of naming the mode
    for rule in ({}, {"chunk_accel_rule": "v1"}, {"chunk_accel_rule": "v2"}):
        for named in (
            {"inference_mode": mode},
            {"rtc": mode == "rtc"} if mode == "rtc" else {"inference_mode": mode},
        ):
            err = refused(tmp_path, {"chunk_accel": True, **rule, **named})
            assert (err.code, err.field) == (
                "chunk_accel_requires_plain",
                "chunk_accel",
            ), (rule, named)


def test_v3_rtc_and_vlash_conflicts_are_the_ordinary_mode_errors(tmp_path):
    err = refused(tmp_path, v3(rtc=True, inference_mode="plain"))
    assert (err.code, err.field) == ("inference_mode_conflict", "rtc")
    err = refused(tmp_path, v3(inference_mode="vlash", vlash_overlap_steps=10))
    assert err.code == "vlash_overlap_out_of_range"
    err = refused(tmp_path, v3(inference_mode="rtc", vlash_overlap_steps=2))
    assert err.code == "vlash_overlap_not_allowed"
    err = refused(tmp_path, v3(inference_mode="fast"))
    assert err.code == "inference_mode_invalid"


def test_v3_vlash_still_needs_a_vlash_capable_model(tmp_path):
    err = refused(
        tmp_path,
        v3(inference_mode="vlash"),
        mdl=model(config="pi05_fr3_all"),
    )
    assert (err.code, err.field) == ("vlash_model_incompatible", "model_id")
    # RTC and plain do not care
    form_for(tmp_path, v3(inference_mode="rtc"), mdl=model(config="pi05_fr3_all"))
    form_for(tmp_path, v3(inference_mode="plain"), mdl=model(config="pi05_fr3_all"))


@pytest.mark.parametrize("mode", ["plain", "rtc", "vlash"])
def test_a_mode_dropped_from_v3_is_refused_and_the_others_still_run(
    tmp_path, monkeypatch, mode
):
    # the one-line cut: CHUNK_ACCEL_V3_MODES without a mode
    from levi.marvel0 import inference_mode as I

    rest = tuple(m for m in I.CHUNK_ACCEL_V3_MODES if m != mode)
    monkeypatch.setattr(I, "CHUNK_ACCEL_V3_MODES", rest)
    err = refused(tmp_path, v3(inference_mode=mode))
    assert (err.code, err.field) == ("chunk_accel_v3_mode_disabled", "chunk_accel")
    assert err.extra["modes"] == list(rest)
    for other in rest:
        assert form_for(tmp_path, v3(inference_mode=other))[2].inference_mode == other
    # the other rules and the plain commands are not touched
    form_for(tmp_path, {"chunk_accel": True})
    form_for(tmp_path, {"inference_mode": mode})


def test_v3_hidden_from_the_page_is_an_invalid_rule_not_a_way_past_plain_only(
    tmp_path, monkeypatch
):
    # CHUNK_ACCEL_RULES = ("v1", "v2") hides the whole of v3 (design section 15)
    from levi.marvel0 import inference_mode as I

    monkeypatch.setattr(I, "CHUNK_ACCEL_RULES", ("v1", "v2"))
    for mode in ("plain", "rtc", "vlash"):
        err = refused(tmp_path, v3(inference_mode=mode))
        assert err.code in ("chunk_accel_rule_invalid", "chunk_accel_requires_plain")
    err = refused(tmp_path, v3(inference_mode="plain"))
    assert (err.code, err.field) == ("chunk_accel_rule_invalid", "chunk_accel_rule")
    assert "v1 or v2" in err.message
    assert form_for(tmp_path, {"chunk_accel": True, "chunk_accel_rule": "v2"})[2]


@pytest.mark.parametrize("hz", [5, 20, 25, 50])
def test_v3_runs_at_10hz_only(tmp_path, hz):
    err = refused(tmp_path, v3(control_hz=hz))
    assert (err.code, err.field) == ("chunk_accel_requires_10hz", "chunk_accel")


def test_v3_needs_a_binarized_gripper(tmp_path):
    site = make_site(tmp_path, safety={"binarize_gripper": False})
    err = refused(tmp_path, v3(), site=site)
    assert (err.code, err.field) == (
        "chunk_accel_requires_binarized_gripper",
        "chunk_accel",
    )


def test_the_v3_summary_and_warnings_say_what_the_command_makes(tmp_path):
    preview = rendered(
        tmp_path,
        v3(inference_mode="vlash", chunk_accel_lambda=2.5, chunk_accel_alpha=0.01),
    )
    # v3 has no ramp speed: only its own numbers (v1 and v2 keep speed_m_s and tau_s)
    assert preview.control["chunk_accel"] == {
        "enabled": True,
        "experimental": True,
        "rule": "v3",
        "mode": "vlash",
        "lambda_max": 2.5,
        "alpha": 0.01,
    }
    warnings = {w["code"]: w for w in preview.warnings}
    assert {"chunk_accel_v3", "chunk_accel_v3_alpha"} <= set(warnings)
    assert "chunk_accel_experimental" not in warnings
    assert warnings["chunk_accel_v3"]["params"] == {
        "mode": "vlash",
        "lambda_max": "2.5",
    }
    assert warnings["chunk_accel_v3_alpha"]["params"] == {"alpha": "0.01"}
    # the other two rules keep their warnings
    assert "chunk_accel_experimental" in [
        w["code"] for w in rendered(tmp_path, {"chunk_accel": True}).warnings
    ]


def test_v3_round_trips_through_verify_argv_for_every_option(tmp_path):
    from levi.marvel0 import inference_mode as I

    for mode in I.CHUNK_ACCEL_V3_MODES:
        for lam in I.CHUNK_ACCEL_V3_LAMBDAS:
            for alpha in I.CHUNK_ACCEL_V3_ALPHAS:
                site, mdl, form = form_for(
                    tmp_path,
                    v3(
                        inference_mode=mode,
                        chunk_accel_lambda=lam,
                        chunk_accel_alpha=alpha,
                    ),
                )
                C.verify_argv(C.render(site, mdl, form).argv, site, mdl.restricted)


def test_the_v3_argv_cannot_be_relabelled(tmp_path):
    from levi.marvel0.inference_mode import (
        CHUNK_ACCEL_CLIENT,
        CHUNK_ACCEL_PHASE_CLIENT,
        VLASH_CLIENT,
    )

    site, mdl, form = form_for(tmp_path, v3(inference_mode="rtc"))
    argv = C.render(site, mdl, form).argv

    def check(changed, match=None):
        with pytest.raises(C.SelfCheckError, match=match):
            C.verify_argv(changed, site, mdl.restricted)

    at = {t.split("=")[0]: i for i, t in enumerate(argv) if t.startswith("--phase-")}
    # a mode that does not agree with --rtc, an unknown mode, no mode, no number
    check(
        [
            ("--phase-mode=plain" if i == at["--phase-mode"] else t)
            for i, t in enumerate(argv)
        ]
    )
    check(
        [
            ("--phase-mode=vlash" if i == at["--phase-mode"] else t)
            for i, t in enumerate(argv)
        ]
    )
    check(
        [
            ("--phase-mode=fast" if i == at["--phase-mode"] else t)
            for i, t in enumerate(argv)
        ],
        "plain, rtc or vlash",
    )
    for flag in ("--phase-mode", "--phase-lambda-max", "--phase-alpha"):
        check([t for i, t in enumerate(argv) if i != at[flag]])
        check(argv + [argv[at[flag]]], "twice")
    # numbers the page does not offer, in a good command
    for flag, bad in (
        ("--phase-lambda-max", "1.5"),
        ("--phase-lambda-max", "3.5"),
        ("--phase-lambda-max", "2.2"),
        ("--phase-lambda-max", "nan"),
        ("--phase-lambda-max", "abc"),
        ("--phase-alpha", "0.02"),
        ("--phase-alpha", "0.0"),
    ):
        check([(f"{flag}={bad}" if i == at[flag] else t) for i, t in enumerate(argv)])
    # the flag's other spelling (two tokens)
    check(
        argv[: at["--phase-alpha"]]
        + ["--phase-alpha", "0.005"]
        + argv[at["--phase-alpha"] + 1 :]
    )
    # the phase client takes no --accel-rule and no other rate
    check(argv + ["--accel-rule=v2"], "accelerated client")
    check(argv + ["--control-hz=20"])
    # --phase-* flags with any other client
    for client in (C.SCRIPT, CHUNK_ACCEL_CLIENT, VLASH_CLIENT):
        check([client if t == CHUNK_ACCEL_PHASE_CLIENT else t for t in argv], "phase")
    # and an ordinary or v1/v2 command given them
    _, _, v1 = form_for(tmp_path, {"chunk_accel": True})
    check(C.render(site, mdl, v1).argv + phase_flags(argv))
    _, _, rtc = form_for(tmp_path, {"rtc": True})
    check(C.render(site, mdl, rtc).argv + phase_flags(argv), "phase")
    # a v3 command given the v1/v2 client: its group and note are v3's
    check([CHUNK_ACCEL_CLIENT if t == CHUNK_ACCEL_PHASE_CLIENT else t for t in argv])


def test_the_v3_vlash_argv_needs_its_overlap_and_no_rtc(tmp_path):
    site, mdl, form = form_for(
        tmp_path, v3(inference_mode="vlash", vlash_overlap_steps=3)
    )
    argv = C.render(site, mdl, form).argv
    assert "--vlash-overlap-steps=3" in argv
    C.verify_argv(argv, site, mdl.restricted)
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(
            [t for t in argv if t != "--vlash-overlap-steps=3"], site, mdl.restricted
        )
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(argv + ["--rtc"], site, mdl.restricted)
    with pytest.raises(C.SelfCheckError):
        C.verify_argv(argv + ["--open-loop-horizon=6"], site, mdl.restricted)


def test_the_relaxation_of_the_plain_only_rule_is_tagged_in_the_code_once():
    # check_relaxed.py (WP4) wants the ledger row E12 and one tag in this file
    source = (ROOT / "levi/marvel0/command.py").read_text()
    tags = re.findall(r"RELAXED\[2026-11-01\] E(\d+) was: ", source)
    assert tags == ["12"]


# ---- rule v3's optional first-close cap (--phase-first-close-cap) ----


def test_without_the_first_close_cap_the_command_is_the_one_it_always_was(tmp_path):
    for body in (v3(), v3(chunk_accel_first_close_cap=None)):
        form = form_for(tmp_path, body)[2]
        assert form.chunk_accel_first_close_cap is None
        preview = rendered(tmp_path, body)
        assert not any(t.startswith("--phase-first-close-cap") for t in preview.argv)
        assert "first_close_cap" not in form.note
        assert "first_close_cap" not in preview.control["chunk_accel"]
        assert not any(
            "first_close_cap" in w.get("params", {}) for w in preview.warnings
        )


@pytest.mark.parametrize("value", [1, 1.0, 1.5, 2, 2.4, 3, 3.0])
def test_a_first_close_cap_is_one_flag_after_the_alpha(tmp_path, value):
    body = v3(chunk_accel_first_close_cap=value)
    form = form_for(tmp_path, body)[2]
    assert form.chunk_accel_first_close_cap == float(value)
    assert isinstance(form.chunk_accel_first_close_cap, float)
    preview = rendered(tmp_path, body)
    cap = C.marvel0_site.number(value)
    flags = phase_flags(preview.argv)
    assert len(flags) == 4 and flags[3] == f"--phase-first-close-cap={cap}"
    assert preview.control["chunk_accel"]["first_close_cap"] == float(value)
    assert f"first_close_cap={cap}" in form.note
    warning = {w["code"]: w for w in preview.warnings}["chunk_accel_v3"]
    assert warning["params"]["first_close_cap"] == cap
    # the rest of the command is the one without the field, but for the note that names it
    plain = rendered(tmp_path, v3()).argv
    rest = [
        t.replace(f" first_close_cap={cap}", "")
        for t in preview.argv
        if t != f"--phase-first-close-cap={cap}"
    ]
    assert rest == plain


def test_a_first_close_cap_is_recorded_in_the_note_only_when_set(tmp_path):
    form = form_for(
        tmp_path, v3(chunk_accel_lambda=2.5, chunk_accel_first_close_cap=1.5)
    )[2]
    assert "lambda=2.5 alpha=0.005 first_close_cap=1.5 horizon=" in form.note
    # a chosen note is kept
    assert (
        form_for(tmp_path, v3(chunk_accel_first_close_cap=1.5, note="mine"))[2].note
        == "mine"
    )


@pytest.mark.parametrize(
    "lam,cap,ok",
    [
        (None, 3.0, True),
        (2.0, 2.0, True),
        (2.0, 2.01, False),
        (2.5, 3.0, False),
        (2.5, 2.5, True),
        (None, 0.99, False),
        (None, 3.01, False),
        (None, 0, False),
        (None, -1.0, False),
        (None, math.nan, False),
        (None, math.inf, False),
    ],
)
def test_the_first_close_cap_is_in_range_and_not_above_the_lambda(
    tmp_path, lam, cap, ok
):
    body = v3(chunk_accel_first_close_cap=cap)
    if lam is not None:
        body["chunk_accel_lambda"] = lam
    if ok:
        assert form_for(tmp_path, body)[2].chunk_accel_first_close_cap == cap
        return
    err = refused(tmp_path, body)
    assert (err.code, err.field) == (
        "chunk_accel_first_close_cap_invalid",
        "chunk_accel_first_close_cap",
    )
    assert err.extra["lambda_max"] == (3.0 if lam is None else lam)


@pytest.mark.parametrize("value", ["1.5", True, [1.5], {"x": 1}])
def test_the_first_close_cap_must_be_a_number(tmp_path, value):
    err = refused(tmp_path, v3(chunk_accel_first_close_cap=value))
    assert (err.code, err.field) == ("invalid_type", "chunk_accel_first_close_cap")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"chunk_accel": False},
        {"chunk_accel": True},
        {"chunk_accel": True, "chunk_accel_rule": "v1"},
        {"chunk_accel": True, "chunk_accel_rule": "v2"},
    ],
)
def test_the_first_close_cap_belongs_to_rule_v3_only(tmp_path, body):
    err = refused(tmp_path, {**body, "chunk_accel_first_close_cap": 1.5})
    assert (err.code, err.field) == (
        "chunk_accel_v3_field_needs_v3",
        "chunk_accel_first_close_cap",
    )
    form = form_for(tmp_path, {**body, "chunk_accel_first_close_cap": None})[2]
    assert form.chunk_accel_first_close_cap is None


@pytest.mark.parametrize("mode", ["plain", "rtc", "vlash"])
@pytest.mark.parametrize("cap", [None, 1.0, 1.75, 3.0])
def test_the_first_close_cap_round_trips_through_verify_argv(tmp_path, mode, cap):
    extra = {} if cap is None else {"chunk_accel_first_close_cap": cap}
    site, mdl, form = form_for(tmp_path, v3(inference_mode=mode, **extra))
    argv = C.render(site, mdl, form).argv
    C.verify_argv(argv, site, mdl.restricted)  # raises when the read-back form differs
    assert (cap is None) == (
        not any(t.startswith("--phase-first-close-cap") for t in argv)
    )


def test_a_tampered_first_close_cap_is_refused_by_verify_argv(tmp_path):
    site, mdl, form = form_for(
        tmp_path, v3(chunk_accel_lambda=2.0, chunk_accel_first_close_cap=1.5)
    )
    argv = C.render(site, mdl, form).argv
    for bad in ("0.5", "3.5", "2.5", "nan", "x"):  # 2.5 is above the lambda 2.0
        changed = [
            f"--phase-first-close-cap={bad}"
            if t.startswith("--phase-first-close-cap")
            else t
            for t in argv
        ]
        with pytest.raises(C.SelfCheckError):
            C.verify_argv(changed, site, mdl.restricted)
    # twice, or relabelled as another spelling of the same number, is not what the form makes
    with pytest.raises(C.SelfCheckError):
        C.verify_argv([*argv, "--phase-first-close-cap=1.5"], site, mdl.restricted)
    with pytest.raises(C.SelfCheckError):
        C.verify_argv([t.replace("=1.5", "=1.50") for t in argv], site, mdl.restricted)


def test_the_first_close_cap_flag_belongs_to_the_phase_client(tmp_path):
    site, mdl, form = form_for(tmp_path, {"chunk_accel": True})
    argv = C.render(site, mdl, form).argv
    with pytest.raises(C.SelfCheckError):
        C.verify_argv([*argv, "--phase-first-close-cap=1.5"], site, mdl.restricted)

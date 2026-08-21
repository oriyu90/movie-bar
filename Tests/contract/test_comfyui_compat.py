"""moviebar.api.comfyui_compat.extract_params_from_graph — best-effort
parameter extraction from a ComfyUI-shaped workflow graph (design doc scope
note in the module docstring: not a graph executor, a literal-value walker).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from moviebar.api.comfyui_compat import extract_params_from_graph  # noqa: E402


def test_ksampler_graph_resolves_positive_and_negative_via_links():
    graph = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "a dog runs on the beach"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry, distorted"}},
        "3": {"class_type": "EmptyLatentImage", "inputs": {"width": 1280, "height": 704}},
        "4": {
            "class_type": "KSampler",
            "inputs": {
                "positive": ["1", 0], "negative": ["2", 0],
                "seed": 42, "steps": 30, "cfg": 6.5,
            },
        },
        "5": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "wan2.2-ti2v-5b-q4"}},
    }
    values, ckpt_name = extract_params_from_graph(graph)

    assert values["prompt"] == "a dog runs on the beach"
    assert values["negative_prompt"] == "blurry, distorted"
    assert values["seed"] == 42
    assert values["steps"] == 30
    assert values["guidance"] == 6.5
    assert values["width"] == 1280
    assert values["height"] == 704
    assert ckpt_name == "wan2.2-ti2v-5b-q4"


def test_flat_graph_without_ksampler_falls_back_to_scan():
    graph = {
        "1": {"class_type": "SomeCustomTextNode", "inputs": {"text": "a cat jumps"}},
        "2": {"class_type": "SomeVideoSizeNode", "inputs": {"width": 832, "height": 480, "length": 41}},
    }
    values, ckpt_name = extract_params_from_graph(graph)

    assert values["prompt"] == "a cat jumps"
    assert values["width"] == 832
    assert values["height"] == 480
    assert values["num_frames"] == 41
    assert ckpt_name is None


def test_links_are_not_mistaken_for_literal_values():
    graph = {
        "1": {"class_type": "KSampler", "inputs": {"seed": ["0", 0], "steps": 20}},
    }
    values, _ckpt = extract_params_from_graph(graph)
    assert "seed" not in values  # a link, not a literal -- must not be treated as a value
    assert values["steps"] == 20

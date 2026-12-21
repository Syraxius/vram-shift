"""Bounded local image request. Glimmer specifies the shot, never a shell command."""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROJECT = "teapot"
TRIAL = "01-teapot"
CHOICES = {
    "medium": ("a detailed gouache illustration", "a miniature stop-motion set",
               "a cinematic still-life photograph"),
    "view": ("eye level with the table", "a slightly elevated three-quarter view"),
    "setting": ("a cabin window overlooking a misty pine forest",
                "a rain-streaked window looking across a blue harbor",
                "a little greenhouse with soft out-of-focus greenery"),
    "light": ("late afternoon sunlight from the left", "gentle golden morning light from the right"),
}

def direction():
    return {
        "messages": [
            {"role": "system", "content": "Direct one local ComfyUI still life. Return the render request as JSON."},
            {"role": "user", "content": "Choose the medium, camera angle, setting and light for an inviting "
             "picture of a single red enamel teapot beside one ivory cup. Choose a scene with a beautiful "
             "warm and cool color contrast. The local renderer will execute your choices."},
        ],
        "temperature": 0, "max_tokens": 512,
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "render_still_life", "strict": True, "schema": {
                "type": "object", "additionalProperties": False, "required": list(CHOICES),
                "properties": {k: {"type": "string", "enum": list(v)} for k, v in CHOICES.items()}}}}
    }


def prompt(decision):
    if not isinstance(decision, dict) or decision.keys() != CHOICES.keys() or any(
            decision[k] not in allowed for k, allowed in CHOICES.items()):
        raise ValueError("Unrecognized scene choice")
    return ("Create " + decision["medium"] + " of one round red enamel teapot with a curved black handle "
            "and a single matching lid, beside one small ivory ceramic cup. The spout faces the cup. "
            "Both rest on a honey-colored wooden table, with " + decision["setting"] + " behind them. "
            "Frame the entire teapot and cup from " + decision["view"] + ". Show fine wisps of steam, "
            "glossy highlights on the enamel and soft contact shadows. Use " + decision["light"] +
            " against a cool muted blue-green background. A quiet object-only composition, no people or text.")


def plan(project, text):
    if project != PROJECT:
        raise ValueError("Use the isolated handoff project")
    graph = json.loads((REPO / "workflows/qwen.json").read_bytes())
    graph["5"]["inputs"]["prompt"] = text
    graph["16"]["inputs"]["filename_prefix"] = f"vramshift/{project}/{TRIAL}"
    expected = {"3": "CLIPLoader", "4": "VAELoader", "5": "TextEncodeQwenImage21",
                "9": "EmptyLatentImage", "10": "UNETLoader", "11": "LoraLoaderModelOnly",
                "12": "QwenImage21Cache", "13": "ModelSamplingFlux", "14": "KSampler",
                "15": "VAEDecode", "16": "SaveImage"}
    if {k: node["class_type"] for k, node in graph.items()} != expected:
        raise ValueError("Unexpected workflow nodes")
    if graph["5"]["inputs"]["prompt"] != text or any(
            "image_" in name for name in graph["5"]["inputs"]):
        raise ValueError("Expected text-only conditioning")
    return graph


def verify_render(image, graph):
    """Check a freshly opened Pillow image against the submitted ComfyUI job."""
    latent = graph["9"]["inputs"]
    if image.format != "PNG" or image.size != (latent["width"], latent["height"]):
        raise ValueError("Unexpected render format or resolution")
    embedded = image.info.get("prompt")
    if not isinstance(embedded, str) or json.loads(embedded) != graph:
        raise ValueError("Embedded workflow differs from the submitted graph")
    image.verify()


if __name__ == "__main__":
    sample = {k: options[0] for k, options in CHOICES.items()}
    graph = plan(PROJECT, prompt(sample))
    print("PASS offline Inference graph check", len(graph), "nodes, no submission")

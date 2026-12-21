"""컨셉 원본을 보존하면서 Meshy 입력용 회색·흰 배경 PNG를 별도 생성한다."""

from pathlib import Path
import struct
from uuid import uuid4
import zlib

from openai_client import APIError, OpenAIImageTool, validate_png
from pipeline import SafeToolError, human_record


SHAPE_PROMPT = """Create an image-to-3D modeling input from the reference creature.
Preserve its overall silhouette, proportions, body, and attached appendages. Do not redesign it,
add or remove limbs, or invent a different species. Show ONE entire uncropped organism in a
clear front or slightly three-quarter view that exposes the attached forms, with space around it.
Render the entire creature as an OPAQUE, neutral gray matte clay model, including its membranes.
Use soft neutral lighting and gentle shading to reveal volume and the thickness of thin parts.
Remove ALL decorative patterns, pigmentation, colored textures, emission, glow, bloom,
translucency, refraction, and visible internal organs. Do not flatten it into a silhouette or mask.
Use a PLAIN, SOLID PURE WHITE, OPAQUE BACKGROUND. Leave generous empty white space around
the organism so Meshy's background remover can isolate the entire silhouette. Do NOT request
transparency or an alpha cutout. No checkerboard, gradient, floor, cast shadow, scene, text,
panels, people, or disconnected floating parts. Output a normal PNG.
This is a geometry reference for Meshy, not the final jelly material or exhibition appearance.
"""

MODELING_POLICY = {"id": "2026-10-25-meshy-white-background", "actor": "이기욱",
    "evidence": "같은 모델로 흰 배경 회색 이미지 생성 → Meshy에서 배경 제거",
    "requested_background": "opaque", "background_removal": "user_in_meshy"}


def inspect_alpha(raw):
    """PNG를 수정하지 않고 실제 알파 픽셀을 확인한다. 지원 밖 형식은 미확인이다."""
    validate_png(raw)
    depth, color, interlace = raw[24], raw[25], raw[28]
    if depth != 8 or color not in {4, 6} or interlace:
        return {"status": "unverified", "reason": "supported_alpha_pixels_not_found"}
    bpp = 4 if color == 6 else 2
    position, compressed = 8, []
    while position + 12 <= len(raw):
        size = struct.unpack(">I", raw[position:position + 4])[0]
        if raw[position + 4:position + 8] == b"IDAT":
            compressed.append(raw[position + 8:position + 8 + size])
        position += 12 + size
    stride = 1024 * bpp
    expected = 1024 * (stride + 1)
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(b"".join(compressed), expected + 1)
    except zlib.error:
        return {"status": "unverified", "reason": "invalid_pixel_data"}
    if len(pixels) != expected or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        return {"status": "unverified", "reason": "invalid_pixel_data"}
    previous = bytearray(stride)
    transparent = opaque = 0
    border_clear = True
    for y in range(1024):
        offset = y * (stride + 1)
        filtering = pixels[offset]
        row = bytearray(pixels[offset + 1:offset + stride + 1])
        if filtering > 4:
            return {"status": "unverified", "reason": "invalid_pixel_filter"}
        if filtering:
            for x in range(stride):
                left = row[x - bpp] if x >= bpp else 0
                above = previous[x]
                upper_left = previous[x - bpp] if x >= bpp else 0
                if filtering == 1:
                    predictor = left
                elif filtering == 2:
                    predictor = above
                elif filtering == 3:
                    predictor = (left + above) // 2
                else:
                    p = left + above - upper_left
                    a, b, c = abs(p - left), abs(p - above), abs(p - upper_left)
                    predictor = left if a <= b and a <= c else (above if b <= c else upper_left)
                row[x] = (row[x] + predictor) & 255
        alpha = row[bpp - 1::bpp]
        border_clear = border_clear and alpha[0] == 0 and alpha[-1] == 0
        if y in {0, 1023}:
            border_clear = border_clear and alpha.count(0) == 1024
        transparent += alpha.count(0)
        opaque += alpha.count(255)
        previous = row
    return {"status": "verified" if transparent and opaque and border_clear else "unverified",
            "transparent_pixels": transparent, "opaque_pixels": opaque,
            "transparent_border": border_clear,
            "limitation": "알파 픽셀만 검사. 회색 몸체·형태 보존·3D 품질은 사람 확인 필요"}


class ModelingImageTool(OpenAIImageTool):
    def __init__(self, client, flow, source, record):
        super().__init__(client)
        path = flow.checked(source)
        reference = {"artifact": source, "source_name": path.name,
                     "purpose": "형태와 부속지를 유지하고 무늬·색·발광을 제거. 불투명 회색 몸체와 단색 흰 배경. 배경은 사용자가 Meshy에서 제거."}
        self.reference_files = [(path, reference)]
        self.input_scope = {"kind": "saved_prompt_and_selected_references", "references": [reference],
            "consent": {"human": record, "recipient": "OpenAI", "uses": ["image_api_edit"],
                        "file_hashes": [source["sha256"]]}}
        self.tool_id += ":meshy-gray-white"

    def payload(self, prompt):
        return {**super().payload(prompt), "background": "opaque"}


def generate_modeling_input(flow, tool, source, record):
    """호출 전에 UI에서 실제 파일·용도·비용을 보여 주고 사람의 확인을 받아야 한다."""
    record = human_record(record["actor"], record["evidence"])
    flow.validate_tool(tool)
    with flow.edit() as state:
        flow.require(state, "image_review", "external_3d")
        if source not in state["images"]:
            raise ValueError("현재 작업에서 확인할 수 있는 생성 원본을 선택하세요.")
        flow.checked(source)
        scope = tool.scope()
        if (scope["references"][0]["artifact"] != source or len(scope["references"]) != 1
                or scope["consent"]["human"]["actor"] != record["actor"]
                or scope["consent"]["human"]["evidence"] != record["evidence"]):
            raise ValueError("3D 입력용 파일 전송 범위와 사람의 확인이 다릅니다.")
        attempts = state.setdefault("modeling_attempts", [])
        if attempts and attempts[-1]["status"] == "started":
            attempts[-1]["status"] = "interrupted_unknown"
        attempt = {"id": uuid4().hex, "status": "started", "source": source,
                   "prompt": SHAPE_PROMPT, "human": record, "input_scope": scope,
                   "tool_id": tool.tool_id, "automatic_retries": 0, "output_policy": dict(MODELING_POLICY)}
        output = flow.folder / "3D입력_원본" / attempt["id"]
        output.mkdir(parents=True, exist_ok=False)
        attempts.append(attempt)
        flow.save(state, "modeling_image_started", dict(attempt))
        try:
            paths = list(tool.generate(prompt=SHAPE_PROMPT, output_dir=output))
            if len(paths) != 1:
                raise ValueError("3D 입력용 이미지는 1장씩 생성합니다.")
            path = Path(paths[0]).resolve()
            if not path.is_relative_to(output.resolve()):
                raise ValueError("3D 입력 원본의 저장 위치를 확인하세요.")
            validate_png(path.read_bytes())
            asset = flow.artifact(path)
            result = {**asset, "purpose": "meshy_input", "source_image": source,
                      "requested_background": "opaque", "output_policy": dict(MODELING_POLICY),
                      "background_check": {"status": "human_review_required", "expected": "plain_white",
                                           "removal": "사용자가 Meshy에서 Remove Background 실행"}}
        except Exception as error:
            attempt.update(status="failed", error_type=type(error).__name__)
            if isinstance(error, APIError) and error.details:
                attempt["error_details"] = dict(error.details)
            flow.save(state, "modeling_image_failed", dict(attempt))
            if isinstance(error, SafeToolError):
                raise RuntimeError(str(error)) from None
            raise RuntimeError("3D 입력 이미지 생성에 실패했습니다. 원본·기록을 보존하고 자동 재시도하지 않았습니다.") from None
        attempt["status"] = "completed"
        state["images"].append(result)
        state["stage"] = "image_review"
        state.pop("selected", None)
        state.pop("image_selection", None)
        flow.save(state, "modeling_image_requires_human", result)
        return result

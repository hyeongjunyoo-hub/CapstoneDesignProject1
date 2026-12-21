"""Codex가 호출하는 로컬 작업 기록 도구. 생성·검수·판정은 수행하지 않는다."""

import argparse
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pipeline import Workflow


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent


def project_path(value):
    """Mac의 한글 파일명 표기 차이를 처리하고 프로젝트 안의 경로만 허용한다."""
    requested = Path(value)
    path = requested if requested.is_absolute() else PROJECT / requested
    if not path.exists():
        for form in ("NFD", "NFC"):
            candidate = Path(unicodedata.normalize(form, str(path)))
            if candidate.exists():
                path = candidate
                break
    path = path.resolve()
    if not path.is_relative_to(PROJECT.resolve()):
        raise ValueError("프로젝트 안의 경로를 지정하세요.")
    return path


def reference_inventory(source, save=None):
    directory = project_path(source)
    if not directory.is_dir():
        raise ValueError("이미지 폴더를 찾을 수 없습니다.")
    entries = []
    extensions = {".png", ".jpg", ".jpeg", ".webp"}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in extensions:
            continue
        # 파일명·확장자는 유효한 이미지 내용이나 이용 권한의 증거가 아니다.
        if not path.resolve().is_relative_to(PROJECT.resolve()):
            continue
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
        entries.append({"경로": str(path.relative_to(PROJECT)), "바이트": size,
                        "sha256": digest.hexdigest(), "참고_역할": "미지정",
                        "육안_검토": "이 목록에서는 확인하지 않음",
                        "출처_이용조건": "확인 필요", "외부_전송": "확인 대기"})
    result = {"작성시각": datetime.now(ZoneInfo("Asia/Seoul")).isoformat(),
              "대상폴더": str(directory.relative_to(PROJECT)), "파일수": len(entries),
              "주의": "로컬 목록이며 이미지 검증·학습 데이터 선정·외부 전송 승인을 뜻하지 않습니다.",
              "파일": entries}
    if save:
        destination = project_path(save)
        # 기존 목록에 사람이 적은 검토·출처 정보를 덮어쓰지 않는다.
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return {"저장경로": str(destination), "파일수": len(entries), "외부전송": "없음"}
    return result


def initialize(identifier, root=None):
    root = Path(root) if root is not None else ROOT
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", identifier):
        raise ValueError("식별자는 영문 소문자로 시작하는 48자 이내 영문·숫자·밑줄·하이픈을 사용하세요.")
    template = (root / "양식/생물_작업기록.md").read_text(encoding="utf-8")
    date = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    record = template.replace("빈 양식이다. 실제 작업 폴더에 복사해 사용한다. 빈칸은 미정이며 AI가 임의로 확정하지 않는다.",
                              "실제 개체 작업 기록이다. 빈칸은 미정이며 AI가 임의로 확정하지 않는다.")
    record = record.replace("- 개체 식별자:", f"- 개체 식별자: {identifier}", 1)
    record = record.replace("- 작성·갱신일:", f"- 작성·갱신일: {date}", 1)
    record = record.replace("- 현재 단계:", "- 현재 단계: 컨셉 협의 대기", 1)
    folder = root / "작업" / identifier
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir(exist_ok=False)
    (folder / "작업기록.md").write_text(record, encoding="utf-8")
    for name in ("입력", "이미지_원본", "이미지_수정본", "검수"):
        (folder / name).mkdir()
    from work_layout import ensure_layout
    ensure_layout(folder)
    return {"식별자": identifier, "상태": "컨셉 협의 대기", "작업기록": str(folder / "작업기록.md")}


def list_work(root=None, mode="production"):
    root = Path(root) if root is not None else ROOT
    entries = []
    for record in sorted((root / "작업").glob("*/작업기록.md")):
        content = record.read_text(encoding="utf-8")
        stage = next((line.removeprefix("- 현재 단계:").strip()
                      for line in content.splitlines() if line.startswith("- 현재 단계:")), "기록 없음")
        stage_source = "작업기록.md"
        if (record.parent / "흐름/state.json").exists():
            stage = Workflow(record.parent, mode=mode).status()["stage_label"]
            stage_source = "흐름/state.json"
        entries.append({"식별자": record.parent.name, "기록된_단계": stage,
                        "단계_출처": stage_source,
                        "작업기록": str(record)})
    return {"작업": entries, "주의": "단계는 저장된 기록이며 실제 생성·검수 완료 여부를 자동 검증한 결과가 아닙니다."}


def main():
    parser = argparse.ArgumentParser(description="생물 작업 기록 생성·조회 (외부 서비스 호출 없음)")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("init", help="새 작업 생성. 같은 식별자의 기존 폴더는 덮어쓰지 않음")
    create.add_argument("identifier")
    commands.add_parser("list", help="저장된 작업 단계 조회")
    references = commands.add_parser("refs", help="원본을 수정하지 않고 로컬 참고 이미지 목록 작성")
    references.add_argument("--source", default=str(ROOT/'생물레퍼런스이미지'), help="참고 이미지 폴더 (기본: Agent_AI/생물레퍼런스이미지)")
    references.add_argument("--save", help="새 JSON 목록 경로. 기존 파일은 덮어쓰지 않음")
    args = parser.parse_args()
    try:
        if args.command == "init":
            result = initialize(args.identifier)
        elif args.command == "refs":
            result = reference_inventory(args.source, args.save)
        else:
            result = list_work()
    except (OSError, ValueError) as error:
        parser.exit(1, f"작업 중단: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

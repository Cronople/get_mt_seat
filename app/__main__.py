"""`python -m app`            → 런처 (브라우저에서 열림)
`python -m app setup`      → 설치·환경 화면 (install 스크립트가 마지막에 실행)
`python -m app run <프로필>` → 예매 보조 실행 (런처가 내부적으로 사용)
`python -m app migrate`    → v1 data/*.txt 프로필을 JSON으로 변환
"""
import sys


def _main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "run":
        from .runner import main
        return main(argv[1:])
    if argv and argv[0] == "migrate":
        from .config import ProfileStore, migrate_legacy_dir
        from .paths import LEGACY_DATA_DIR
        done, failed = migrate_legacy_dir(LEGACY_DATA_DIR, ProfileStore(), overwrite="--overwrite" in argv)
        print("변환됨:", ", ".join(done) or "없음")
        for f in failed:
            print("실패:", f)
        return 1 if failed else 0
    from .web.server import serve
    return serve("/setup" if argv and argv[0] == "setup" else "/")


if __name__ == "__main__":
    sys.exit(_main())

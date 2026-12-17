"""Contract tests for the hardened container deployment."""

import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import container_smoke

PROJECT_ROOT = Path(__file__).parents[2]


def test_dockerfile_uses_pinned_runtime_and_non_root_entrypoint() -> None:
    """確認 image 固定 Alpine base／FFmpeg 版本，安裝 locked app 並以 app 執行。"""
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text()

    assert (
        "python:3.12-alpine@sha256:4c47124a8391cb7a9f571164147d154777cf012a4ece5f86097130d7a4478111"
    ) in dockerfile
    assert "ARG FFMPEG_VERSION=8.1.3-r0" in dockerfile
    assert "ghcr.io/astral-sh/uv:" in dockerfile
    assert "COPY --from=uv" in dockerfile
    assert "UV_PROJECT_ENVIRONMENT=/opt/venv" in dockerfile
    assert "uv sync --frozen --no-dev" in dockerfile
    assert "COPY --from=builder /opt/venv /opt/venv" in dockerfile
    assert 'apk add --no-cache "ffmpeg=${FFMPEG_VERSION}"' in dockerfile
    assert "addgroup -S -g 10001 app" in dockerfile
    assert "adduser -S -D -H -u 10001 -G app" in dockerfile
    assert "apt-get" not in dockerfile
    assert "groupadd" not in dockerfile
    assert "useradd" not in dockerfile
    assert "/build/.venv" not in dockerfile
    assert "pip install" not in dockerfile
    assert "gallery-dl==1.32.7" not in dockerfile
    assert "yt-dlp" not in dockerfile
    assert "USER app" in dockerfile
    assert '"sns_media_list.app:create_app", "--factory"' in dockerfile
    assert '"--workers", "1"' in dockerfile
    assert "FFMPEG_VERSION" in dockerfile
    assert "ffmpeg" in dockerfile
    assert "COPY LICENSES" in dockerfile


def test_runtime_apk_pins_apply_only_the_approved_security_remediation() -> None:
    """確認 runtime 明確安裝核准修復版本，不依浮動全面升級掩蓋 gate。"""
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text()
    runtime = dockerfile.split("FROM ${PYTHON_IMAGE}")[-1]
    for package in (
        "brotli-libs=1.2.1-r0",
        "krb5-libs=1.22.3-r0",
        "libexpat=2.10.0-r0",
        "libx11=1.8.14-r0",
        "musl=1.2.6-r3",
        "musl-utils=1.2.6-r3",
        "zlib=1.4-r0",
        "pcre2=10.49-r0",
    ):
        assert f'"{package}"' in runtime
    assert "apk upgrade" not in dockerfile
    assert "/edge/" not in dockerfile


@pytest.mark.parametrize("version", ["8.1.3", "8.1.2"])
def test_ffmpeg_runtime_check_rejects_the_previous_patch(
    monkeypatch: pytest.MonkeyPatch,
    version: str,
) -> None:
    """確認 smoke 真正接受新 FFmpeg runtime，而不再接受舊候選版本。"""

    def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
        """提供指定版本的外部命令結果，保留正式版本判斷邏輯。"""
        assert command == ["docker", "exec", "fixture-container", "ffmpeg", "-version"]
        return subprocess.CompletedProcess(command, 0, f"ffmpeg version {version} Copyright\n", "")

    monkeypatch.setattr(container_smoke, "run_command", run_command)
    if version == "8.1.3":
        container_smoke.verify_ffmpeg("fixture-container")
    else:
        with pytest.raises(RuntimeError, match="does not match"):
            container_smoke.verify_ffmpeg("fixture-container")


def test_dockerignore_excludes_cookie_material_from_build_context() -> None:
    """Verify Docker builds cannot send local credential files to a builder."""
    dockerignore = (PROJECT_ROOT / ".dockerignore").read_text()

    assert "secrets/" in dockerignore
    assert "*.cookies.txt" in dockerignore
    assert "cookies.txt" in dockerignore
    assert "x-cookies.txt" in dockerignore
    assert "gallery-dl.conf" in dockerignore


def test_ffmpeg_license_notice_is_shipped() -> None:
    """確認 Alpine FFmpeg runtime 的授權 notice 已隨 image 提供。"""
    notice = (PROJECT_ROOT / "LICENSES" / "ffmpeg.txt").read_text()

    assert "FFmpeg" in notice
    assert "Alpine 3.24" in notice
    assert "8.1.3-r0" in notice
    assert "GPL-2.0-or-later" in notice
    assert "LGPL-2.1-or-later" in notice
    assert "ffmpeg.org" in notice


def test_pcre2_license_notice_is_shipped() -> None:
    """確認 pinned Alpine PCRE2 runtime 的 BSD notice 隨 image 提供。"""
    notice = (PROJECT_ROOT / "LICENSES" / "pcre2.txt").read_text()
    assert "pcre2 10.49-r0" in notice
    assert "BSD-3-Clause WITH PCRE2-exception" in notice
    assert "pcre.org" in notice


def test_gallery_license_notice_is_shipped() -> None:
    """確認授權 notice 版本與專案精確 pin 一致並納入 image context。"""
    notice = (PROJECT_ROOT / "LICENSES" / "gallery-dl.txt").read_text()
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [
        dependency.removeprefix("gallery-dl==")
        for dependency in project["project"]["dependencies"]
        if isinstance(dependency, str) and dependency.startswith("gallery-dl==")
    ]

    assert len(pins) == 1
    assert f"gallery-dl {pins[0]}" in notice
    assert f"gallery-dl version {pins[0]}" in notice
    assert f"/v{pins[0]}" in notice
    assert "GPL-2.0-only" in notice
    assert "codeberg.org/mikf/gallery-dl" in notice


def test_compose_enforces_single_non_root_read_only_service() -> None:
    """Verify Compose exposes one worker with bounded ephemeral storage."""
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()

    assert compose.count("\n  app:") == 1
    assert "read_only: true" in compose
    assert 'user: "10001:10001"' in compose
    assert "tmpfs:" in compose
    assert "/tmp:size=64m" in compose
    assert "healthcheck:" in compose
    assert '- --workers\n      - "1"' in compose
    assert "127.0.0.1:${SNS_MEDIA_HOST_PORT:-8000}:8000" in compose
    assert "cap_drop:" in compose
    assert "- ALL" in compose
    assert "no-new-privileges:true" in compose
    assert "pids_limit:" in compose
    assert "volumes:" not in compose
    assert "/media" not in compose


def test_compose_healthcheck_probes_local_liveness_with_busybox_wget() -> None:
    """確認健康檢查以 BusyBox wget 直接 GET 容器內 /healthz，不另啟 Python 或經代理。

    以整段文字比對鎖定 CMD 參數、固定本機 URL 與時間設定，避免僅改其中一項時仍通過。
    """
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()

    expected = (
        "    healthcheck:\n"
        "      test:\n"
        "        - CMD\n"
        "        - busybox\n"
        "        - wget\n"
        "        - -Y\n"
        '        - "off"\n'
        "        - -q\n"
        "        - -T\n"
        '        - "3"\n'
        "        - -O\n"
        "        - /dev/null\n"
        "        - http://127.0.0.1:8000/healthz\n"
        "      interval: 60s\n"
        "      timeout: 5s\n"
        "      retries: 3\n"
        "      start_period: 10s\n"
    )
    assert expected in compose
    assert compose.count("healthcheck:") == 1
    assert "urllib.request" not in compose


def test_compose_documents_bounded_runtime_settings() -> None:
    """Verify Compose carries the documented network and resource limits."""
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()

    for setting in (
        "SNS_MEDIA_TOKEN_TTL_SECONDS",
        "SNS_MEDIA_TOKEN_CAPACITY",
        "SNS_MEDIA_EXTRACTION_TIMEOUT_SECONDS",
        "SNS_MEDIA_EXTRACTION_BODY_LIMIT_BYTES",
        "SNS_MEDIA_MAX_DOWNLOAD_BYTES",
        "SNS_MEDIA_MEDIA_RESPONSE_TIMEOUT_SECONDS",
        "SNS_MEDIA_MAX_REDIRECTS",
        "SNS_MEDIA_MAX_EXTRACTIONS",
        "SNS_MEDIA_MAX_DOWNLOADS",
        "SNS_MEDIA_MAX_DOWNLOADS_PER_CLIENT",
        "SNS_MEDIA_RATE_LIMIT_WINDOW_SECONDS",
        "SNS_MEDIA_RATE_LIMIT_EXTRACTION_ATTEMPTS",
        "SNS_MEDIA_RATE_LIMIT_MEDIA_ATTEMPTS",
        "SNS_MEDIA_RATE_LIMIT_IDENTITY_CAPACITY",
        "SNS_MEDIA_GENERATED_PREVIEWS_ENABLED",
        "SNS_MEDIA_THUMBNAIL_INPUT_BYTES",
        "SNS_MEDIA_THUMBNAIL_OUTPUT_BYTES",
        "SNS_MEDIA_THUMBNAIL_TIMEOUT_SECONDS",
        "SNS_MEDIA_THUMBNAIL_CONCURRENCY",
        "SNS_MEDIA_THUMBNAIL_CACHE_BYTES",
        "SNS_MEDIA_THUMBNAIL_MAX_EDGE",
    ):
        assert setting in compose


def test_mcp_override_preserves_hardened_single_service_boundary() -> None:
    """MCP 預設關閉，啟用 overlay 只能更改 environment，不新增 ingress 或 storage。"""
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()
    overlay = (PROJECT_ROOT / "docker-compose.mcp.yaml").read_text()
    assert 'SNS_MEDIA_MCP_ENABLED: "false"' in compose
    assert 'SNS_MEDIA_MCP_MAX_REQUEST_BODY_BYTES: "65536"' in compose
    assert 'SNS_MEDIA_MCP_ENABLED: "true"' in overlay
    for forbidden in ("ports:", "volumes:", "command:", "user:", "read_only:"):
        assert forbidden not in overlay
    assert "127.0.0.1:${SNS_MEDIA_HOST_PORT:-8000}:8000" in compose


def test_mcp_proxy_keeps_auth_and_uses_protocol_sized_streaming_location() -> None:
    """MCP 專屬 location 不放寬 REST body，且沿用可信驗證／無敏感 access log。"""
    nginx = (PROJECT_ROOT / "deploy/nginx/sns-media-list.conf").read_text()
    mcp = nginx.partition("location = /mcp {")[2].partition("\n    }")[0]
    assert mcp
    assert "client_max_body_size 64k;" in mcp
    assert "proxy_buffering off;" in mcp
    assert "proxy_read_timeout 300s;" in mcp
    assert "access_log off;" in mcp
    assert 'proxy_set_header Authorization "";' in mcp
    assert 'proxy_set_header Cookie "";' in mcp
    assert "auth_basic_user_file" in nginx
    assert "client_max_body_size 4k;" in nginx.partition("location = /mcp")[0]


def test_platform_auth_overrides_mount_independent_read_only_cookie_files() -> None:
    """Verify each optional platform override exposes only a fixed read-only path."""
    overrides = {
        "docker-compose.instagram-auth.yaml": (
            "SNS_MEDIA_INSTAGRAM_COOKIE_HOST_FILE",
            "SNS_MEDIA_INSTAGRAM_COOKIE_FILE",
            "/run/secrets/instagram.cookies.txt",
        ),
        "docker-compose.x-auth.yaml": (
            "SNS_MEDIA_X_COOKIE_HOST_FILE",
            "SNS_MEDIA_X_COOKIE_FILE",
            "/run/secrets/x-cookies.txt",
        ),
    }

    for filename, required_values in overrides.items():
        override = (PROJECT_ROOT / filename).read_text()
        for value in required_values:
            assert value in override
        assert "read_only: true" in override
        assert "session-cookie-value" not in override


def test_default_compose_has_no_platform_cookie_values_or_secret_mounts() -> None:
    """Verify anonymous deployment remains free of credential material and mounts."""
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()

    assert "COOKIE_FILE" not in compose
    assert "/run/secrets" not in compose
    assert "session-cookie-value" not in compose


def test_nginx_example_authenticates_and_suppresses_sensitive_logs() -> None:
    """Verify the reverse-proxy example gates access and never logs token routes."""
    nginx = (PROJECT_ROOT / "deploy" / "nginx" / "sns-media-list.conf").read_text()

    assert "auth_basic" in nginx
    assert "auth_basic_user_file" in nginx
    assert "location ^~ /api/media/" in nginx
    assert "access_log off;" in nginx
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in nginx
    assert 'proxy_set_header Forwarded "";' in nginx
    assert 'proxy_set_header Cookie "";' in nginx
    assert 'proxy_set_header Authorization "";' in nginx
    assert 'proxy_set_header Proxy-Authorization "";' in nginx
    assert "proxy_hide_header Set-Cookie;" in nginx
    assert "proxy_buffering off;" in nginx
    assert "proxy_read_timeout 300s;" in nginx
    assert "client_max_body_size 4k;" in nginx


def test_nginx_syntax_check_has_local_and_pinned_container_paths() -> None:
    """Verify Nginx syntax validation is repeatable without an installed binary."""
    checker = (PROJECT_ROOT / "scripts" / "check_nginx_config.py").read_text()

    assert '"nginx", "-t"' in checker
    assert "docker" in checker
    assert "nginx@sha256:" in checker


def test_instagram_cookie_setting_matches_the_mounted_filename() -> None:
    """驗證 Instagram Cookie overlay 的設定路徑與掛載檔名一致，使用點號分隔檔名。"""
    override = (PROJECT_ROOT / "docker-compose.instagram-auth.yaml").read_text()

    assert "target: /run/secrets/instagram.cookies.txt" in override
    assert "SNS_MEDIA_INSTAGRAM_COOKIE_FILE: /run/secrets/instagram.cookies.txt" in override
    assert "instagram-cookies.txt" not in override


def test_story_diagnostics_smoke_uses_external_readonly_fixtures() -> None:
    """驗證 Story diagnostics smoke 使用唯讀 fake inputs 且不開 access log。"""
    smoke_script = (PROJECT_ROOT / "scripts" / "container_story_diagnostics_smoke.py").read_text()

    for required in (
        '"SNS_MEDIA_STORY_DIAGNOSTICS_IMAGE"',
        'f"sns-media-list:story-diagnostics-{uuid.uuid4().hex[:12]}"',
        "read_only: true",
        'FAKE_GALLERY_PATH = "/opt/venv/bin/gallery-dl"',
        'COOKIE_CONTAINER_PATH = "/run/secrets/instagram-cookies.txt"',
        '"--no-access-log"',
        '"unknown-stderr"',
        '"unknown-datajob"',
        '"invalid-json"',
        '"configured-http-403"',
        '"story_auth_required"',
        '"platform_authentication_failed"',
        '"extractor_process_unclassified"',
        '"extractor_invalid_output"',
        '"extractor_platform_error"',
        '"failure_stage"',
        '"extractor_diagnostic_source"',
        '"extractor_error_type"',
        '"extractor_exit_code"',
        '"extractor_http_statuses"',
        '"message": "HTTP 403 Forbidden PRIVATE_CONTAINER_RAW_DIAGNOSTIC"',
        "extractor_diagnostics=",
        '"down", "--remove-orphans"',
    ):
        assert required in smoke_script


def test_container_smoke_script_checks_runtime_boundaries() -> None:
    """確認 container smoke 驗證啟動、隔離與 Alpine FFmpeg runtime。"""
    smoke_script = (PROJECT_ROOT / "scripts" / "container_smoke.py").read_text()

    for check in (
        '"config", "--quiet"',
        '"up", "-d"',
        "State.Health.Status",
        "expected 10001",
        '"ffmpeg", "-version"',
        "8.1.3",
        '"uvicorn", "--version"',
        "read-only root filesystem check failed",
        "NetworkSettings.Ports",
        "CapDrop",
        "no-new-privileges",
        "PidsLimit",
        "restart-marker",
        '"stop", "-t", "10"',
        "container_story_diagnostics_smoke.py",
        "SNS_MEDIA_STORY_DIAGNOSTICS_IMAGE",
        "repository digests",
    ):
        assert check in smoke_script


def test_container_smoke_uses_a_per_run_image_tag() -> None:
    """確認 container smoke 使用獨立 image tag，不重標記共享 local image。"""
    compose = (PROJECT_ROOT / "docker-compose.yaml").read_text()
    smoke_script = (PROJECT_ROOT / "scripts" / "container_smoke.py").read_text()

    assert "image: sns-media-list:${SNS_MEDIA_IMAGE_TAG:-local}" in compose
    assert 'image_tag = f"smoke-{os.getpid()}"' in smoke_script
    assert 'environment["SNS_MEDIA_IMAGE_TAG"] = image_tag' in smoke_script
    assert 'image_reference = f"sns-media-list:{image_tag}"' in smoke_script
    assert '"docker",\n                "image",\n                "inspect"' in smoke_script
    assert 'diagnostic_environment["SNS_MEDIA_STORY_DIAGNOSTICS_IMAGE"] = image_reference' in (
        smoke_script
    )


def test_story_diagnostics_smoke_uses_the_same_isolated_per_run_image() -> None:
    """確認 Story 日誌矩陣使用 container smoke 的 per-run image reference。"""
    container_smoke = (PROJECT_ROOT / "scripts" / "container_smoke.py").read_text()
    diagnostics_smoke = (
        PROJECT_ROOT / "scripts" / "container_story_diagnostics_smoke.py"
    ).read_text()

    assert 'diagnostic_environment["SNS_MEDIA_STORY_DIAGNOSTICS_IMAGE"] = image_reference' in (
        container_smoke
    )
    assert "supplied_image = os.environ.get(_CANDIDATE_IMAGE_ENV)" in diagnostics_smoke
    assert "build_candidate=build_image and index == 0" in diagnostics_smoke
    assert 'CANDIDATE_IMAGE = "sns-media-list:story-diagnostics-candidate"' not in (
        diagnostics_smoke
    )

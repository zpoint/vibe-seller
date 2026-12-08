"""Unit tests for the presigned attachment-upload surface (M8).

The contracts, mirroring the M7 download tests:

* **Key parity** — switching skill_uploads and signed_downloads to
  ``app.presigned.derived_key`` must reproduce the EXACT key bytes
  the inline derivations produced (shipped URLs keep verifying).
* **Signing** — the signature covers upload id, user, filename,
  declared size and expiry; the domain tag is task-upload.v2.
* **Refusals at mint** — an over-cap declaration names the ONE
  attachment cap; the per-user pending limit names itself.
* **sha256 on base64** — a mismatching hash is a refusal that names
  both hashes and points at upload_file.
"""

import base64
import hashlib
import hmac
import json
import time

import pytest

from app import attachment_uploads, signed_downloads, skill_uploads
from app.agent_mcp import files as mcp_files
from app.agent_mcp.support import ToolError
from app.config import JWT_SECRET
from app.presigned import derived_key
from app.uploads import ATTACHMENT_MAX_UPLOAD_BYTES

pytestmark = pytest.mark.unit


def _staging(tmp_path, monkeypatch):
    monkeypatch.setattr(
        attachment_uploads, '_uploads_dir', lambda: tmp_path / 'up'
    )
    return tmp_path / 'up'


class TestKeyParity:
    def test_skill_uploads_key_bytes_are_unchanged(self):
        """THE PARITY PIN: the old inline derivation and the shared
        helper must produce identical bytes, or every already-minted
        skill-upload URL stops verifying."""
        old = hmac.new(
            JWT_SECRET.encode('utf-8'),
            b'vibe-seller.skill-upload.v1',
            hashlib.sha256,
        ).digest()
        assert skill_uploads._signing_key() == old
        assert derived_key(b'vibe-seller.skill-upload.v1') == old

    def test_signed_downloads_key_bytes_are_unchanged(self):
        old = hmac.new(
            JWT_SECRET.encode('utf-8'),
            b'vibe-seller.task-download.v2',
            hashlib.sha256,
        ).digest()
        assert signed_downloads._signing_key() == old

    def test_each_domain_has_its_own_key(self):
        assert derived_key(b'vibe-seller.task-upload.v2') != (
            derived_key(b'vibe-seller.task-download.v2')
        )


class TestCreateUpload:
    def test_the_minted_url_shape(self, tmp_path, monkeypatch):
        _staging(tmp_path, monkeypatch)
        out = attachment_uploads.create_upload(
            'user-1', 'report.pdf', 'application/pdf', 1234, 'http://x'
        )
        assert out['put_url'].startswith('http://x/api/attachment-uploads/')
        assert '&sig=' in out['put_url']
        assert out['size'] == 1234
        assert out['expires_at']

    def test_an_over_cap_declaration_names_the_one_cap(
        self, tmp_path, monkeypatch
    ):
        _staging(tmp_path, monkeypatch)
        with pytest.raises(attachment_uploads.UploadError) as exc:
            attachment_uploads.create_upload(
                'user-1',
                'huge.pdf',
                'application/pdf',
                ATTACHMENT_MAX_UPLOAD_BYTES + 1,
                'http://x',
            )
        assert str(ATTACHMENT_MAX_UPLOAD_BYTES) in exc.value.message

    def test_the_cap_is_the_same_number_the_base64_path_uses(self):
        """ONE cap: the presigned path imports the base64 path's
        constant rather than declaring a second one."""
        assert (
            attachment_uploads.ATTACHMENT_MAX_UPLOAD_BYTES
            == mcp_files.MAX_UPLOAD_BYTES
            == ATTACHMENT_MAX_UPLOAD_BYTES
        )

    def test_the_pending_limit_names_itself(self, tmp_path, monkeypatch):
        _staging(tmp_path, monkeypatch)
        for i in range(attachment_uploads.PENDING_PER_USER_LIMIT):
            attachment_uploads.create_upload(
                'user-1', f'a{i}.bin', 'application/octet-stream', 5, 'http://x'
            )
        with pytest.raises(attachment_uploads.UploadError) as exc:
            attachment_uploads.create_upload(
                'user-1',
                'one-more.bin',
                'application/octet-stream',
                5,
                'http://x',
            )
        assert str(attachment_uploads.PENDING_PER_USER_LIMIT) in (
            exc.value.message
        )
        # …and another user is unaffected by user-1's hoard.
        attachment_uploads.create_upload(
            'user-2', 'mine.bin', 'application/octet-stream', 5, 'http://x'
        )

    def test_expired_uploads_stop_counting(self, tmp_path, monkeypatch):
        """An abandoned batch must not lock the agent out: a record
        past its ``expires_at`` has a dead URL — the PUT is refused
        as expired — so it can never become anything and the sweep
        will take it. Windows round 1 watched a 10-mint batch refuse
        the next ``upload_file`` for the whole TTL + grace window
        (~75 minutes)."""
        _staging(tmp_path, monkeypatch)
        for i in range(attachment_uploads.PENDING_PER_USER_LIMIT):
            record = attachment_uploads.create_upload(
                'user-1', f'a{i}.bin', 'application/octet-stream', 5, 'http://x'
            )
            state_path = tmp_path / 'up' / record['upload_id'] / 'state.json'
            state = json.loads(state_path.read_text(encoding='utf-8'))
            state['expires_at'] = int(time.time()) - 1
            state_path.write_text(json.dumps(state), encoding='utf-8')
        minted = attachment_uploads.create_upload(
            'user-1', 'fresh.bin', 'application/octet-stream', 5, 'http://x'
        )
        assert minted['upload_id']

    def test_consumed_uploads_stop_counting(self, tmp_path, monkeypatch):
        """A consumed upload's bytes are gone; only its tombstone
        waits for the sweep — it is not "pending" by the limit's own
        name."""
        _staging(tmp_path, monkeypatch)
        record = attachment_uploads.create_upload(
            'user-1', 'used.pdf', 'application/pdf', 4, 'http://x'
        )
        upload_id = record['upload_id']
        state_path = tmp_path / 'up' / upload_id / 'state.json'
        state = json.loads(state_path.read_text(encoding='utf-8'))
        state.update({
            'status': 'staged',
            'size': 4,
            'sha256': '0' * 64,
        })
        state_path.write_text(json.dumps(state), encoding='utf-8')
        (tmp_path / 'up' / upload_id / 'file.bin').write_bytes(b'data')
        attachment_uploads.consume_uploads('user-1', [upload_id])
        for i in range(attachment_uploads.PENDING_PER_USER_LIMIT):
            attachment_uploads.create_upload(
                'user-1', f'b{i}.bin', 'application/octet-stream', 5, 'http://x'
            )

    def test_a_missing_size_never_mints(self, tmp_path, monkeypatch):
        _staging(tmp_path, monkeypatch)
        with pytest.raises(attachment_uploads.UploadError):
            attachment_uploads.create_upload(
                'user-1', 'x.bin', 'application/octet-stream', None, 'http://x'
            )


class TestConsumeUploads:
    def _staged(self, tmp_path, monkeypatch, user='user-1'):
        _staging(tmp_path, monkeypatch)
        record = attachment_uploads.create_upload(
            user, 'report.pdf', 'application/pdf', 4, 'http://x'
        )
        # Simulate the PUT having landed (the workflow tier exercises
        # the real streaming path).
        upload_id = record['upload_id']
        state = json.loads(
            (tmp_path / 'up' / upload_id / 'state.json').read_text(
                encoding='utf-8'
            )
        )
        (tmp_path / 'up' / upload_id / 'file.bin').write_bytes(b'pdf!')
        state.update({
            'status': 'staged',
            'size': 4,
            'sha256': hashlib.sha256(b'pdf!').hexdigest(),
        })
        (tmp_path / 'up' / upload_id / 'state.json').write_text(
            json.dumps(state), encoding='utf-8'
        )
        return upload_id

    def test_consume_returns_the_bytes_once(self, tmp_path, monkeypatch):
        upload_id = self._staged(tmp_path, monkeypatch)
        [item] = attachment_uploads.consume_uploads('user-1', [upload_id])
        assert item['filename'] == 'report.pdf'
        assert item['data'] == b'pdf!'
        assert item['sha256'] == hashlib.sha256(b'pdf!').hexdigest()
        with pytest.raises(attachment_uploads.UploadError, match='consumed'):
            attachment_uploads.consume_uploads('user-1', [upload_id])

    def test_another_users_upload_is_refused(self, tmp_path, monkeypatch):
        upload_id = self._staged(tmp_path, monkeypatch, user='user-1')
        with pytest.raises(
            attachment_uploads.UploadError, match='another user'
        ):
            attachment_uploads.consume_uploads('user-2', [upload_id])

    def test_a_pending_upload_is_refused(self, tmp_path, monkeypatch):
        _staging(tmp_path, monkeypatch)
        record = attachment_uploads.create_upload(
            'user-1', 'x.bin', 'application/octet-stream', 5, 'http://x'
        )
        with pytest.raises(
            attachment_uploads.UploadError, match='not been uploaded'
        ):
            attachment_uploads.consume_uploads('user-1', [record['upload_id']])


class TestBase64Sha256:
    def _entry(self, sha256=None):
        entry = {
            'filename': 'report.pdf',
            'mime_type': 'application/pdf',
            'content_base64': base64.b64encode(b'pdf!').decode(),
        }
        if sha256 is not None:
            entry['sha256'] = sha256
        return entry

    def test_a_matching_hash_passes(self):
        good = hashlib.sha256(b'pdf!').hexdigest()
        name, mime, data = mcp_files.decode_upload(self._entry(good))
        assert data == b'pdf!'

    def test_a_mismatching_hash_is_refused_with_both_hashes(self):
        with pytest.raises(ToolError) as exc:
            mcp_files.decode_upload(
                self._entry('f' * 64), what='attachments entry'
            )
        message = str(exc.value)
        assert 'sha256' in message
        assert hashlib.sha256(b'pdf!').hexdigest()[:16] in message
        assert 'ffff' in message
        assert 'upload_file' in message

    def test_no_hash_still_passes_for_no_shell_clients(self):
        _, _, data = mcp_files.decode_upload(self._entry())
        assert data == b'pdf!'

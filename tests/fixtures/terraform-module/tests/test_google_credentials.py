"""
The Google Cloud credentials module CI gives the test step with workload identity (module-ci-google in self-test.yml).

No workload identity pool trusts this repository, so nothing here calls Google. The credential configuration is
checked against Google's format by Google's own library, through ``google.auth.default()`` as openvpn's tests use it
(without scopes, which would make it call Google for the project), and its credential source is fetched from GitHub,
as that library does before it calls Google's STS. Never print the request token or the OIDC token: compare them,
and print only claims that aren't secret.

Without the Google options (the module-ci self-test, a workstation) every test here is skipped.
"""

import base64
import hmac
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import google.auth
import pytest
from google.auth import identity_pool
from google.auth.transport.requests import Request


@dataclass(frozen=True)
class GoogleInputs:
    """The workload identity inputs the self-test passes to module CI."""

    provider: str
    service_account: str
    project: str

    # --- Public properties ---

    @property
    def audience(self) -> str:
        """The STS audience: the provider's full resource name on iam.googleapis.com."""
        return f"//iam.googleapis.com/{self.provider}"

    @property
    def oidc_audience(self) -> str:
        """The audience of the GitHub OIDC token: the provider's default audience."""
        return f"https://iam.googleapis.com/{self.provider}"


@pytest.fixture(name="google_inputs")
def fixture_google_inputs(request: pytest.FixtureRequest) -> GoogleInputs:
    """The self-test's Google inputs. Every test that uses it is skipped when the make target passes none."""
    provider = request.config.getoption("--google-provider")
    if provider is None:
        pytest.skip("no Google inputs: module CI runs without workload identity")
    return GoogleInputs(
        provider=provider,
        service_account=request.config.getoption("--google-service-account"),
        project=request.config.getoption("--google-project"),
    )


@pytest.fixture(name="credentials_file")
def fixture_credentials_file(google_inputs: GoogleInputs) -> Path:  # pylint: disable=unused-argument
    """The credential configuration's path, from GOOGLE_APPLICATION_CREDENTIALS."""
    return Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])


def jwt_claims(token: str) -> dict:
    """The claims of a JWT, without checking its signature."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def test_project(google_inputs: GoogleInputs):
    """GOOGLE_PROJECT is the gcp-project input."""
    assert os.environ["GOOGLE_PROJECT"] == google_inputs.project


def test_file_is_private_and_temporary(credentials_file: Path):
    """The file is a regular file of the job's user, mode 0600, in a 0700 directory under RUNNER_TEMP."""
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    assert credentials_file.resolve().parent.parent == runner_temp
    info = credentials_file.lstat()
    assert stat.S_ISREG(info.st_mode)
    assert info.st_uid == os.getuid()
    assert stat.S_IMODE(info.st_mode) == 0o600
    assert stat.S_IMODE(credentials_file.parent.lstat().st_mode) == 0o700


def test_configuration_fields(google_inputs: GoogleInputs, credentials_file: Path):
    """
    Every field of Google's URL-sourced external-account configuration (https://google.aip.dev/auth/4117), with
    service account impersonation, as google-github-actions/auth v2 writes them.
    """
    configuration = json.loads(credentials_file.read_text(encoding="utf-8"))
    headers = configuration["credential_source"].pop("headers")
    url = urlsplit(configuration["credential_source"].pop("url"))
    request_url = urlsplit(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"])
    assert configuration == {
        "type": "external_account",
        "audience": google_inputs.audience,
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "token_url": "https://sts.googleapis.com/v1/token",
        "credential_source": {
            "format": {"type": "json", "subject_token_field_name": "value"},
        },
        "service_account_impersonation_url": (
            "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
            f"{google_inputs.service_account}:generateAccessToken"
        ),
    }
    # The job's OIDC token request URL, with the provider's default audience added to its query.
    assert url._replace(query="") == request_url._replace(query="")
    assert parse_qsl(url.query) == parse_qsl(request_url.query) + [("audience", google_inputs.oidc_audience)]
    assert list(headers) == ["Authorization"]
    # Compared outside the assert, so that a failure doesn't print the token.
    is_request_token = hmac.compare_digest(
        headers["Authorization"], f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"
    )
    assert is_request_token, "the Authorization header isn't the job's OIDC request token"


def test_google_auth_reads_it(google_inputs: GoogleInputs):
    """Google's library finds it through GOOGLE_APPLICATION_CREDENTIALS: URL-sourced identity pool credentials."""
    credentials, project = google.auth.default()
    assert isinstance(credentials, identity_pool.Credentials)
    assert credentials.service_account_email == google_inputs.service_account
    assert credentials.project_number == google_inputs.provider.split("/")[1]
    assert credentials.info["credential_source"]["url"].startswith(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"])
    # Without scopes it doesn't call Google to find the project from its number. openvpn's tests use GOOGLE_PROJECT.
    assert project is None


def test_subject_token_from_github(google_inputs: GoogleInputs):
    """
    Google's library gets the subject token it would exchange with Google's STS: a GitHub OIDC token for this job,
    with the provider's default audience, minted for the called workflow.
    """
    credentials, _ = google.auth.default()
    claims = jwt_claims(credentials.retrieve_subject_token(Request()))
    repository = os.environ["GITHUB_REPOSITORY"]
    assert claims["iss"] == "https://token.actions.githubusercontent.com"
    assert claims["aud"] == google_inputs.oidc_audience
    assert claims["repository"] == repository
    assert claims["job_workflow_ref"].startswith(f"{repository}/.github/workflows/terraform-module-ci.yml@")
    print(f"OIDC token from the credential source: aud={claims['aud']}, job_workflow_ref={claims['job_workflow_ref']}")
    print(f"It is valid for {claims['exp'] - claims['iat']} s; Google's library fetches a new one for each exchange.")

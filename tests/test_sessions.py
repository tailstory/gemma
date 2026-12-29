"""Signing in, repeating and refusing."""

from typing import TYPE_CHECKING

import niquests
import pytest

from gemma import ApiKey, Bearer, CookieLogin, Service, SignInError, log, session
from gemma.sessions import OtherHostError, connect
from tests.conftest import Answer, Received

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.conftest import Api


def in_turn[T](*values: T) -> Callable[[], T]:
    left = iter(values)
    return lambda: next(left)


def test_an_expired_token_is_renewed_once(api: Api) -> None:
    api.answer = lambda request: Answer(200 if request.headers["authorization"] == "Bearer new" else 401)
    connected = connect(Service("things", api.url, Bearer(in_turn("old", "new"))))

    assert connected.get("/a").status_code == 200
    assert connected.get("/b").status_code == 200
    assert [request.path for request in api.received] == ["/a", "/a", "/b"]


def test_a_token_that_never_works_gives_the_refusal_back(api: Api) -> None:
    api.answer = lambda _: Answer(401, {"why": "no"})
    connected = connect(Service("things", api.url, Bearer(in_turn("one", "two"))))

    assert connected.get("/a").json() == {"why": "no"}
    assert len(api.received) == 2


def test_an_api_key_goes_in_its_header(api: Api) -> None:
    connect(Service("things", api.url, ApiKey("API-Key", lambda: "secret"), {"Accept-Version": "2"})).get("/a")

    assert api.received[0].headers["api-key"] == "secret"
    assert api.received[0].headers["accept-version"] == "2"


def cookie_login(api: Api, *sessions: str) -> Service:
    logins = in_turn(*({"sid": name} for name in sessions))
    return Service("things", api.url, CookieLogin(logins, lambda response: response.is_redirect))


def test_a_login_page_means_log_in_again(api: Api) -> None:
    def answer(request: Received) -> Answer:
        if request.headers["cookie"] == "sid=new":
            return Answer(body={"rows": 1})
        return Answer(302, headers={"Location": "/login"})

    api.answer = answer

    assert connect(cookie_login(api, "old", "new")).post("/a", json={"x": 1}).json() == {"rows": 1}
    assert [(request.method, request.path, request.body) for request in api.received] == [
        ("POST", "/a", '{"x": 1}')
    ] * 2


def test_a_login_page_is_never_returned_as_the_answer(api: Api) -> None:
    api.answer = lambda request: Answer() if request.path == "/login" else Answer(302, headers={"Location": "/login"})

    with pytest.raises(SignInError):
        connect(cookie_login(api, "old", "new")).get("/a")


def test_a_redirect_to_another_host_is_not_followed(api: Api) -> None:
    elsewhere = api.url.replace("127.0.0.1", "localhost")
    api.answer = lambda _: Answer(302, headers={"Location": f"{elsewhere}/steal"})

    with pytest.raises(OtherHostError):
        connect(Service("things", api.url, ApiKey("API-Key", lambda: "secret"))).get("/a")
    assert [request.path for request in api.received] == ["/a"]


@pytest.mark.parametrize(
    ("method", "status", "sent"), [("GET", 503, 4), ("POST", 503, 1), ("PATCH", 500, 1), ("POST", 429, 4)]
)
def test_only_what_is_safe_to_repeat_is_repeated(api: Api, method: str, status: int, sent: int) -> None:
    api.answer = lambda _: Answer(status)

    assert connect(Service("things", api.url)).request(method, "/a", json={}).status_code == status
    assert len(api.received) == sent


def test_the_wait_is_what_the_server_asks_for_up_to_a_limit(api: Api, waits: list[float]) -> None:
    asked = in_turn("7", "9000", "soon")
    api.answer = lambda _: Answer(429, headers={"Retry-After": asked()}) if len(api.received) < 4 else Answer()

    connect(Service("things", api.url)).get("/a")

    assert waits == [7, 60, 8]


def test_a_script_is_told_what_the_service_said(api: Api, install: Callable[..., None]) -> None:
    install(Service("things", api.url))
    api.answer = lambda _: Answer(422, {"detail": "no such thing"})

    with pytest.raises(niquests.HTTPError, match="no such thing"):
        session("things").get("/a")


def test_every_attempt_is_logged_without_its_credential(api: Api) -> None:
    api.answer = lambda request: Answer(200 if "new" in request.headers["authorization"] else 401, {"a": 1})
    connect(Service("things", api.url, Bearer(in_turn("old-secret", "new-secret")))).post("/a", json={"b": 2})

    first, second = log.newest(10)
    assert (first.method, first.url, first.status, second.status) == ("POST", f"{api.url}/a", 401, 200)
    assert log.bodies(second.id) == ('{"b": 2}', '{"a": 1}')
    assert b"secret" not in log.path().read_bytes()


def test_a_request_that_got_no_answer_is_logged(api: Api) -> None:
    closed = Service("things", "http://127.0.0.1:1")

    with pytest.raises(niquests.ConnectionError):
        connect(closed).get("/a")

    (entry,) = log.newest(10)
    assert entry.status is None
    assert entry.error is not None
    assert not api.received


def test_a_log_that_cannot_be_written_does_not_lose_the_answer(
    api: Api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEMMA_LOG", str(log.path().parent))

    assert connect(Service("things", api.url)).get("/a").status_code == 200
    assert "not logged" in capsys.readouterr().err

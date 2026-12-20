import re
from typing import Final

import httpx
import pytest
from pydantic import BaseModel

from distillery.core.api import MESH_PROXY_ENV
from distillery.http import Service, connect, field
from distillery.http.testing import FakeService, dropped_reply, json_body

PROXY: Final = "http://localhost:1055"


class ServiceError(Exception):
    pass


class CodedError(ServiceError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


class Thing(BaseModel):
    name: str


class Echo(FakeService):
    """Answers ``/things`` with the name it was sent, and anything else with a problem."""

    url = "https://service.test/v1"

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/things":
            return httpx.Response(200, json={"name": json_body(request)["name"]})
        if request.url.path == "/v1/text":
            return httpx.Response(200, text="not json")
        if request.url.path == "/v1/dropped":
            return dropped_reply(b"first\n")
        return httpx.Response(404, json={"detail": "no such thing", "code": "MISSING"})


@pytest.fixture
def echo() -> Echo:
    return Echo()


@pytest.fixture
def service(echo: Echo) -> Service:
    return Service(echo.client(), ServiceError)


def test_a_reply_parses_into_its_model(service: Service) -> None:
    response = service.request("POST", "/things", json={"name": "a"})
    assert service.parse(response, Thing) == Thing(name="a")


def test_an_error_reply_names_the_request_status_and_detail(service: Service) -> None:
    with pytest.raises(ServiceError, match=r"^GET /v1/nope: 404 no such thing$"):
        service.call("GET", "/nope")


def test_an_error_reply_without_its_detail_quotes_the_body(echo: Echo) -> None:
    service = Service(echo.client(), ServiceError, detail="message")
    with pytest.raises(
        ServiceError, match=re.escape('GET /v1/nope: 404 {"detail":"no such thing"')
    ):
        service.call("GET", "/nope")


def test_an_unexpected_reply_is_an_error(service: Service) -> None:
    with pytest.raises(ServiceError, match="GET /v1/text: unexpected reply"):
        service.parse(service.call("GET", "/text"), Thing)


@pytest.mark.parametrize("status", [500, 503])
def test_a_failing_service_raises_the_service_error(
    echo: Echo, service: Service, status: int
) -> None:
    echo.failure = status
    with pytest.raises(ServiceError, match=f"POST /v1/things: {status} $"):
        service.call("POST", "/things", json={"name": "a"})


def test_a_request_without_a_reply_raises_the_service_error(echo: Echo, service: Service) -> None:
    echo.unreachable = True
    with pytest.raises(ServiceError, match=r"^GET /things: unreachable$"):
        service.request("GET", "/things")


def test_a_streamed_reply_is_read_as_it_arrives(service: Service) -> None:
    with service.stream("GET", "/text") as response:
        assert list(response.iter_lines()) == ["not json"]


def test_a_streamed_error_reply_raises_the_error_failed_gives(service: Service) -> None:
    with (
        pytest.raises(ServiceError, match=r"^GET /v1/nope: 404 no such thing$"),
        service.stream("GET", "/nope"),
    ):
        pass


def test_a_streamed_reply_whose_body_stops_arriving_raises_the_service_error(
    service: Service,
) -> None:
    lines: list[str] = []
    with (
        pytest.raises(ServiceError, match=r"^GET /dropped: the connection dropped$"),
        service.stream("GET", "/dropped") as response,
    ):
        lines.extend(response.iter_lines())
    assert lines == ["first"]


def test_failed_gives_an_error_that_carries_more_of_the_reply(echo: Echo) -> None:
    class Coded(Service):
        def failed(self, response: httpx.Response) -> Exception:
            return CodedError(self.describe(response), field(response, "code"))

    with pytest.raises(CodedError) as raised:
        Coded(echo.client(), ServiceError).call("GET", "/nope")
    assert raised.value.code == "MISSING"


@pytest.mark.parametrize(
    ("body", "value"),
    [({"code": "X"}, "X"), ({"code": 3}, ""), ([1], ""), (None, "")],
)
def test_field_reads_only_text_fields_of_json_objects(body: object, value: str) -> None:
    response = httpx.Response(400, json=body) if body is not None else httpx.Response(400)
    assert field(response, "code") == value


@pytest.mark.parametrize("proxy", [None, PROXY])
def test_clients_go_through_the_mesh_proxy_on_mesh_nodes(
    monkeypatch: pytest.MonkeyPatch, proxy: str | None
) -> None:
    for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(variable, raising=False)
    if proxy is not None:
        monkeypatch.setenv(MESH_PROXY_ENV, proxy)
    client = connect("https://service.test", timeout_seconds=5, headers={"X-Key": "k"})
    mounts = client._mounts  # pyright: ignore[reportPrivateUsage]
    assert [pattern.pattern for pattern in mounts] == ([] if proxy is None else ["all://"])
    assert client.headers["X-Key"] == "k"
    assert client.timeout == httpx.Timeout(5)

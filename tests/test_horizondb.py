"""Exercise the hosted SQL connection contract without issuing a live Azure token."""
from types import SimpleNamespace
from unittest.mock import Mock, call

from azure.core.exceptions import ClientAuthenticationError
import pytest

from ontology_fusion import horizondb

WRITER = "fusion.rw.cluster123.eastus.horizondb.azure.com"
DSN = f"host={WRITER} port=5432 user=fusion_api dbname=fusion sslmode=verify-full sslrootcert=/app/ca.pem"


def test_horizondb_obtains_token_for_each_physical_connection(monkeypatch):
    monkeypatch.setenv("FUSION_DATABASE_TARGET", "horizondb")
    credential = Mock()
    credential.get_token.side_effect = [SimpleNamespace(token="first"), SimpleNamespace(token="renewed")]
    driver = Mock()
    monkeypatch.setattr(horizondb.psycopg, "connect", driver)
    connect = horizondb.database_connector(DSN, lambda: credential)
    credential.get_token.assert_not_called()
    connect()
    connect()
    assert credential.get_token.call_args_list == [call("https://ossrdbms-aad.database.windows.net/.default")] * 2
    for index, password in enumerate(["first", "renewed"]):
        assert driver.call_args_list[index] == call(
            host=WRITER, port="5432", user="fusion_api", dbname="fusion", sslmode="verify-full",
            sslrootcert="/app/ca.pem", password=password, autocommit=False, connect_timeout=10,
            target_session_attrs="read-write", gssencmode="disable", ssl_min_protocol_version="TLSv1.2",
        )


@pytest.mark.parametrize("invalid_dsn", [
    DSN.replace("verify-full", "require"), DSN + " password=private", "invalid-private",
    DSN.replace(WRITER, "defaultpool.fusion.ro.cluster123.eastus.horizondb.azure.com"),
    DSN.replace(WRITER, "/tmp"), DSN.replace(WRITER, WRITER + ".example.org"),
    DSN.replace(WRITER, WRITER + ",untrusted.example.org"), DSN + " service=private",
    DSN.replace("user=fusion_api ", ""), DSN.replace("dbname=fusion ", ""),
])
def test_horizondb_rejects_unsafe_configuration_before_requesting_identity(monkeypatch, invalid_dsn):
    monkeypatch.setenv("FUSION_DATABASE_TARGET", "horizondb")
    identity = Mock()
    with pytest.raises(ValueError) as error:
        horizondb.database_connector(invalid_dsn, identity)
    identity.assert_not_called()
    assert "private" not in str(error.value)


def test_horizondb_identity_failure_cannot_fall_back_to_password(monkeypatch):
    monkeypatch.setenv("FUSION_DATABASE_TARGET", "horizondb")
    credential = Mock()
    credential.get_token.side_effect = ClientAuthenticationError("identity unavailable")
    driver = Mock()
    monkeypatch.setattr(horizondb.psycopg, "connect", driver)
    with pytest.raises(ClientAuthenticationError):
        horizondb.database_connector(DSN, lambda: credential)()
    driver.assert_not_called()


@pytest.mark.parametrize("target", [None, "postgres"])
def test_existing_postgres_connections_keep_their_dsn(target, monkeypatch):
    monkeypatch.delenv("FUSION_DATABASE_TARGET", raising=False)
    if target is not None:
        monkeypatch.setenv("FUSION_DATABASE_TARGET", target)
    identity = Mock()
    driver = Mock()
    monkeypatch.setattr(horizondb.psycopg, "connect", driver)
    dsn = "postgresql://runtime@localhost/existing"
    horizondb.database_connector(dsn, identity)()
    identity.assert_not_called()
    driver.assert_called_once_with(dsn, autocommit=False, connect_timeout=10)


def test_unknown_database_target_fails_closed(monkeypatch):
    monkeypatch.setenv("FUSION_DATABASE_TARGET", "horizon")
    with pytest.raises(ValueError, match="FUSION_DATABASE_TARGET"):
        horizondb.database_connector(DSN, Mock())

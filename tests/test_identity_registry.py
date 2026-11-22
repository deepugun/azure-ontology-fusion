import pytest
from ontology_fusion.identity_registry import IdentityRegistry


def proposal(registry, **changes):
    kwargs = dict(
        tenant="a",
        entity_type="Organization",
        left_id="doc:1",
        right_id="fabric:1",
        reason="matching verified identifier",
        score=1.0,
        actor="discovery-agent",
    )
    kwargs.update(changes)
    return registry.propose(**kwargs)


def test_approval_audit_revoke_and_persistence(tmp_path):
    path = tmp_path / "identities.db"
    r = IdentityRegistry(path)
    p = proposal(r)
    assert r.approved_links(tenant="a") == []
    approved = r.decide(
        tenant="a",
        proposal_id=p.proposal_id,
        decision="approved",
        expected_version=1,
        actor="steward",
        rationale="checked source identifiers",
    )
    assert approved.version == 2
    assert len(IdentityRegistry(path).approved_links(tenant="a")) == 1
    r.decide(
        tenant="a",
        proposal_id=p.proposal_id,
        decision="revoked",
        expected_version=2,
        actor="steward",
        rationale="upstream identifier was reused",
    )
    assert r.approved_links(tenant="a") == []
    assert [e["action"] for e in r.history(tenant="a", proposal_id=p.proposal_id)] == [
        "proposed",
        "approved",
        "revoked",
    ]


def test_conflict_and_stale_decision(tmp_path):
    r = IdentityRegistry(tmp_path / "r.db")
    a = proposal(r)
    b = proposal(r, right_id="fabric:2")
    r.decide(
        tenant="a",
        proposal_id=a.proposal_id,
        decision="approved",
        expected_version=1,
        actor="steward",
        rationale="verified",
    )
    with pytest.raises(ValueError, match="conflicting"):
        r.decide(
            tenant="a",
            proposal_id=b.proposal_id,
            decision="approved",
            expected_version=1,
            actor="steward",
            rationale="verified",
        )
    with pytest.raises(ValueError, match="stale"):
        r.decide(
            tenant="a",
            proposal_id=a.proposal_id,
            decision="revoked",
            expected_version=1,
            actor="steward",
            rationale="verified",
        )
    assert r.get(tenant="a", proposal_id=b.proposal_id).status == "pending"


def test_tenant_scope_and_invalid_transitions(tmp_path):
    r = IdentityRegistry(tmp_path / "r.db")
    p = proposal(r)
    with pytest.raises(KeyError):
        r.get(tenant="b", proposal_id=p.proposal_id)
    with pytest.raises(KeyError):
        r.decide(
            tenant="b",
            proposal_id=p.proposal_id,
            decision="approved",
            expected_version=1,
            actor="steward",
            rationale="verified",
        )
    with pytest.raises(ValueError, match="invalid state"):
        r.decide(
            tenant="a",
            proposal_id=p.proposal_id,
            decision="revoked",
            expected_version=1,
            actor="steward",
            rationale="premature",
        )
    with pytest.raises(ValueError, match="already"):
        proposal(r, left_id="fabric:1", right_id="doc:1")
    assert r.get(tenant="a", proposal_id=p.proposal_id).status == "pending"


def test_input_rejection(tmp_path):
    r = IdentityRegistry(tmp_path / "r.db")
    with pytest.raises(ValueError):
        proposal(r, tenant=" ")
    with pytest.raises(ValueError):
        proposal(r, right_id="doc:1")
    with pytest.raises(ValueError):
        proposal(r, score=float("nan"))

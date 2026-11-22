"""Executable profile requirements for the current one-submission fact pipeline."""
from .contracts import ExtractionProfile
from .temporal import _iri


def validate_application_profile(profile: ExtractionProfile) -> None:
    """Check mappings needed to construct entities, time intervals and fact slots."""
    fields = {field.name: field for field in profile.fields}
    if not profile.version.strip():
        raise ValueError("Application profiles require a nonempty ontology version")
    if not fields[profile.identity_field].required:
        raise ValueError(f"Identity field {profile.identity_field} must be required")
    for name in ("effectiveDate", "expiryDate"):
        if name not in fields or fields[name].datatype != "date" or not fields[name].required:
            raise ValueError(f"Application profiles require a required date field named {name}")

    domains = {field.domain for field in profile.fields}
    predicates = set()
    for mapping in [*profile.fields, *profile.relationships]:
        _iri(mapping.domain)
        _iri(mapping.predicate)
        if mapping.predicate in predicates:
            raise ValueError(f"Application profile maps predicate more than once: {mapping.predicate}")
        predicates.add(mapping.predicate)
    for field in profile.fields:
        if "" in field.qualifiers:
            raise ValueError(f"Qualifier keys for {field.name} must be nonempty")
    for relation in profile.relationships:
        _iri(relation.range)
        for endpoint in (relation.domain, relation.range):
            if endpoint not in domains:
                raise ValueError(f"Relationship {relation.predicate} needs a mapped field on class {endpoint}")

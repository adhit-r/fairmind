import uuid

from sqlalchemy.dialects.postgresql import psycopg2
from sqlalchemy.orm import Session

from database.models import Organization, OrganizationMember, User
from tests import pg


def test_org_member_user_id_binds_as_text_for_postgres():
    # org_members.user_id is varchar in Postgres (users.id is varchar); a ::UUID bind
    # raises "operator does not exist: character varying = uuid" on every membership check.
    compiled = (OrganizationMember.__table__.c.user_id == uuid.uuid4()).compile(dialect=psycopg2.dialect())
    assert "::UUID" not in str(compiled)
    (value,) = compiled.construct_params().values()
    bound = compiled.binds["user_id_1"].type.bind_processor(psycopg2.dialect())
    assert isinstance(bound(value) if bound else value, str)


def test_membership_writes_use_the_association_and_both_shortcuts_read_it():
    assert User.organizations.property.viewonly
    assert Organization.users.property.viewonly
    with Session(pg.fresh_engine()) as session:
        owner = User(email="owner@example.test", username="owner")
        member = User(email="member@example.test", username="member")
        session.add_all([owner, member])
        session.flush()
        org = Organization(name="Example", slug="example", owner_id=owner.id)
        org.members.append(OrganizationMember(user=member, inviter=owner, role="editor"))
        session.add(org)
        session.commit()

        assert org.users == [member]
        assert member.organizations == [org]
        assert owner.organizations == []
        (membership,) = org.members
        assert membership.role == "editor"
        assert membership.inviter is owner
        assert membership.user is member

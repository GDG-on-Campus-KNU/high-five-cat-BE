import sqlite3
from uuid import uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from src.config import StatusCode
from src.modules import db


@pytest.fixture(autouse=True)
def database(tmp_path):
    path = tmp_path / "test.sqlite3"
    assert db.db_init(path)
    return path


def make_user(sub: str = "sub-a", nickname: str = "냥집사") -> db.User:
    user = db.db_create_user(sub, f"{sub}@knu.ac.kr", nickname)
    assert isinstance(user, db.User)
    return user


def make_image(user: db.User, cat_id: int | None = 1, location_id: int = 1, **kwargs) -> db.Image:
    image = db.db_save_image(
        user_id=user.id,
        location_id=location_id,
        file_name=kwargs.pop("file_name", None) or f"{uuid4()}.jpg",
        cat_id=cat_id,
        ai_score=kwargs.pop("ai_score", 0.9),
    )
    assert image is not None
    return image


def set_uploaded_at(image_id: int, uploaded_at: int) -> None:
    with db._session() as session, session.begin():
        session.execute(
            update(db.Image).where(db.Image.id == image_id).values(uploaded_at=uploaded_at)
        )


def test_tables_are_strict_and_foreign_keys_on(database):
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT name, strict FROM pragma_table_list WHERE name IN ('users', 'images')"
        ).fetchall()
        strict = dict(rows)

    assert strict == {"users": 1, "images": 1}

    with db._session() as session:
        assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


# ── 사용자 ─────────────────────────────────────────────


def test_unregistered_user_is_not_found():
    assert db.db_get_user_by_google_sub("nobody") is None


def test_create_user_then_find_by_google_sub():
    user = make_user()
    found = db.db_get_user_by_google_sub("sub-a")
    assert found is not None
    assert (found.id, found.nickname) == (user.id, "냥집사")


def test_create_user_strips_nickname():
    user = make_user(nickname="  냥집사  ")
    assert user.nickname == "냥집사"


def test_nickname_duplicate_is_case_insensitive():
    make_user("sub-a", "Cat")
    assert db.db_create_user("sub-b", "b@knu.ac.kr", "cat") == StatusCode.NICKNAME_DUPLICATED


@pytest.mark.parametrize("nickname", ["a", "   ", "x" * 21])
def test_invalid_nickname_is_rejected(nickname):
    assert db.db_create_user("sub-a", "a@knu.ac.kr", nickname) == StatusCode.INVALID_NICKNAME


def test_double_signup_returns_existing_user():
    first = make_user("sub-a", "냥집사")
    again = db.db_create_user("sub-a", "a@knu.ac.kr", "다른닉네임")
    assert isinstance(again, db.User)
    assert again.id == first.id
    assert again.nickname == "냥집사"


# ── 사진 ───────────────────────────────────────────────


def test_save_image_sets_review_status_from_cat_id():
    user = make_user()
    matched = make_image(user, cat_id=3, ai_score=0.92)
    pending = make_image(user, cat_id=None, ai_score=0.31)

    assert (matched.review_status, matched.cat_id) == (db.REVIEW_MATCHED, 3)
    assert (pending.review_status, pending.cat_id) == (db.REVIEW_PENDING, None)
    assert pending.ai_score == pytest.approx(0.31)
    assert matched.uploaded_at > 0


def test_save_image_requires_existing_user():
    assert (
        db.db_save_image(user_id=999, location_id=1, file_name="x.jpg", cat_id=1, ai_score=None)
        is None
    )


def test_save_image_rejects_duplicate_file_name():
    user = make_user()
    make_image(user, file_name="same.jpg")
    assert (
        db.db_save_image(
            user_id=user.id, location_id=1, file_name="same.jpg", cat_id=1, ai_score=None
        )
        is None
    )


def test_matched_without_cat_id_violates_check():
    user = make_user()
    with pytest.raises(IntegrityError), db._session() as session, session.begin():
        session.add(
            db.Image(
                user_id=user.id,
                location_id=1,
                file_name="bad.jpg",
                cat_id=None,
                review_status=db.REVIEW_MATCHED,
            )
        )


def test_dex_groups_my_matched_images_by_cat():
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")

    first = make_image(me, cat_id=1)
    second = make_image(me, cat_id=1)
    make_image(me, cat_id=2)
    make_image(me, cat_id=None)  # pending은 도감에 안 들어간다
    make_image(other, cat_id=3)  # 남의 사진도 안 들어간다
    set_uploaded_at(first.id, 1000)
    set_uploaded_at(second.id, 2000)

    dex = db.db_list_dex(me.id)
    assert set(dex) == {1, 2}
    assert dex[1] == (1000, 2)
    assert dex[2][1] == 1


def test_cat_images_are_mine_and_newest_first():
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    old = make_image(me, cat_id=1)
    new = make_image(me, cat_id=1)
    make_image(other, cat_id=1)
    set_uploaded_at(old.id, 1000)
    set_uploaded_at(new.id, 2000)

    assert [image.id for image in db.db_list_cat_images(me.id, 1)] == [new.id, old.id]


def test_recent_images_for_map():
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")

    stale = make_image(me, cat_id=1)
    fresh = make_image(other, cat_id=2)
    unknown = make_image(me, cat_id=None)
    rejected = make_image(me, cat_id=None)
    assert db.db_review_image(rejected.id, None)

    set_uploaded_at(stale.id, 1000)
    set_uploaded_at(fresh.id, 5000)
    set_uploaded_at(unknown.id, 4000)
    set_uploaded_at(rejected.id, 4500)

    recent = db.db_list_recent_images(since=2000)
    assert [(image.id, nickname) for image, nickname in recent] == [
        (fresh.id, "남이"),
        (unknown.id, "나야"),
    ]


# ── 운영자 검토 ────────────────────────────────────────


def test_review_pending_image():
    user = make_user()
    to_match = make_image(user, cat_id=None)
    to_reject = make_image(user, cat_id=None)
    make_image(user, cat_id=1)

    assert [image.id for image in db.db_list_pending_images()] == [to_match.id, to_reject.id]

    assert db.db_review_image(to_match.id, 7)
    assert db.db_review_image(to_reject.id, None)
    assert db.db_list_pending_images() == []

    matched = db.db_get_image(to_match.id)
    rejected = db.db_get_image(to_reject.id)
    assert (matched.review_status, matched.cat_id) == (db.REVIEW_MATCHED, 7)
    assert (rejected.review_status, rejected.cat_id) == (db.REVIEW_REJECTED, None)


def test_review_only_pending_images():
    user = make_user()
    matched = make_image(user, cat_id=1)
    assert not db.db_review_image(matched.id, 2)
    assert not db.db_review_image(999, 2)


# ── 정합성 검사 ────────────────────────────────────────


def test_verify_reference_ids():
    user = make_user()
    make_image(user, cat_id=1, location_id=10)
    make_image(user, cat_id=None, location_id=20)

    db.db_verify_reference_ids({10, 20}, {1})
    db.db_verify_reference_ids({10, 20})  # cats.json이 없으면 고양이 검사는 건너뛴다

    with pytest.raises(RuntimeError, match="locations=\\{20\\}"):
        db.db_verify_reference_ids({10}, {1})

    with pytest.raises(RuntimeError, match="cats=\\{1\\}"):
        db.db_verify_reference_ids({10, 20}, set())

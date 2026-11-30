import json
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from src.config import CAT_CATALOG, StatusCode, load_cat_catalog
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


def make_image(user: db.User, cat_id: int = 1, location_id: int = 1, **kwargs) -> db.Image:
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
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(
            "SELECT name, strict FROM pragma_table_list WHERE name IN ('users', 'cats', 'images')"
        ).fetchall()
        strict = dict(rows)

    assert strict == {"users": 1, "cats": 1, "images": 1}

    with db._session() as session:
        assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_init_applies_catalog_names_to_existing_cats(database, tmp_path, monkeypatch):
    stmt = select(db.Cat.cat_id, db.Cat.cat_name, db.Cat.species).order_by(db.Cat.cat_id)
    expected = [(cat_id, name, "고양이") for cat_id, name in sorted(CAT_CATALOG.items())]
    with db._session() as session:
        assert session.execute(stmt).all() == expected
    photo = make_image(make_user(), cat_id=1)

    edited_names = {**CAT_CATALOG, 1: "새 이름"}
    edited_catalog = tmp_path / "cats.json"
    edited_catalog.write_text(
        json.dumps([{"animalId": cat_id, "name": name} for cat_id, name in edited_names.items()]),
        encoding="utf-8",
    )
    monkeypatch.setattr(db, "CAT_CATALOG", load_cat_catalog(edited_catalog))

    assert db.db_init(database)
    with db._session() as session:
        assert session.execute(stmt).all() == [
            (cat_id, name, "고양이") for cat_id, name in sorted(edited_names.items())
        ]
    assert db.db_get_image(photo.id).cat_id == 1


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


def test_save_image():
    user = make_user()
    image = make_image(user, cat_id=3, ai_score=0.92)

    assert image.cat_id == 3
    assert image.ai_score == pytest.approx(0.92)
    assert image.uploaded_at > 0


@pytest.mark.parametrize("missing", ["cat_id", "ai_score"])
def test_save_image_requires_cat_and_score(missing):
    user = make_user()
    values = {"cat_id": 1, "ai_score": 0.9, missing: None}
    assert (
        db.db_save_image(user_id=user.id, location_id=1, file_name="x.jpg", **values) is None
    )


def test_save_image_rejects_unregistered_cat():
    user = make_user()
    assert (
        db.db_save_image(user_id=user.id, location_id=1, file_name="x.jpg", cat_id=99, ai_score=0.9)
        is None
    )


def test_many_images_point_to_one_cat():
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")
    images = [make_image(me, cat_id=2), make_image(me, cat_id=2), make_image(other, cat_id=2)]

    with db._session() as session:
        cat = session.get(db.Cat, 2)
        cat_ids = {session.get(db.Image, image.id).cat_id for image in images}

    assert (cat.cat_name, cat.species) == (CAT_CATALOG[2], "고양이")
    assert cat_ids == {2}


def test_save_image_requires_existing_user():
    assert (
        db.db_save_image(user_id=999, location_id=1, file_name="x.jpg", cat_id=1, ai_score=0.9)
        is None
    )


def test_save_image_rejects_duplicate_file_name():
    user = make_user()
    make_image(user, file_name="same.jpg")
    assert (
        db.db_save_image(
            user_id=user.id, location_id=1, file_name="same.jpg", cat_id=1, ai_score=0.9
        )
        is None
    )


def test_dex_groups_my_matched_images_by_cat():
    me = make_user("sub-a", "나야")
    other = make_user("sub-b", "남이")

    first = make_image(me, cat_id=1)
    second = make_image(me, cat_id=1)
    make_image(me, cat_id=2)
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


# ── 정합성 검사 ────────────────────────────────────────


def test_verify_reference_ids():
    user = make_user()
    make_image(user, cat_id=1, location_id=10)
    make_image(user, cat_id=2, location_id=20)

    db.db_verify_reference_ids({10, 20}, {1, 2})
    db.db_verify_reference_ids({10, 20})  # cats.json이 없으면 고양이 검사는 건너뛴다

    with pytest.raises(RuntimeError, match="locations=\\{20\\}"):
        db.db_verify_reference_ids({10}, {1})

    with pytest.raises(RuntimeError, match="cats=\\{2\\}"):
        db.db_verify_reference_ids({10, 20}, {1})

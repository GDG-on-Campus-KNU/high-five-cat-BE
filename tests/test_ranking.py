import sqlite3

from src.config import StatusCode
from src.modules import db

URL = "/api/v1/ranking/list"


def make_user(sub: str, nickname: str) -> db.User:
    user = db.db_create_user(sub, f"{sub}@knu.ac.kr", nickname)
    assert isinstance(user, db.User)
    return user


def save_photo(user_id: int | None, cat_id: int, file_name: str) -> db.Image:
    saved = db.db_save_image(
        user_id=user_id,
        location_id=1,
        file_name=file_name,
        cat_id=cat_id,
        ai_score=0.95,
    )
    assert saved is not None
    return saved


def test_ranking_is_public_and_empty_when_no_users(client):
    response = client.get(URL)

    assert response.status_code == 200
    assert response.json() == {"byDiscoveredCats": [], "byUploadCount": []}


def test_ranking_tracks_distinct_cats_and_total_uploads_separately(client):
    alice = make_user("sub-alice", "치즈집사")
    bob = make_user("sub-bob", "도감왕")
    charlie = make_user("sub-charlie", "동점자")
    guest_ignored = make_user("sub-newbie", "새내기")

    # alice: 고양이 1마리(cat 1)만 3번 촬영 -> discovered=1, uploads=3
    save_photo(alice.id, 1, "a1.jpg")
    save_photo(alice.id, 1, "a2.jpg")
    save_photo(alice.id, 1, "a3.jpg")

    # bob: 고양이 2마리(cat 1, 2) 각 1번 촬영 -> discovered=2, uploads=2
    save_photo(bob.id, 1, "b1.jpg")
    save_photo(bob.id, 2, "b2.jpg")

    # charlie: 고양이 2마리(cat 2, 3) 각 1번 촬영 -> bob과 도감·업로드 모두 동점 (id가 더 큼)
    save_photo(charlie.id, 2, "c1.jpg")
    save_photo(charlie.id, 3, "c2.jpg")

    # 비로그인 업로드는 어떤 계정의 랭킹에도 집계되지 않는다
    save_photo(None, 1, "anon.jpg")

    response = client.get(URL)
    assert response.status_code == 200
    body = response.json()

    assert body["byDiscoveredCats"] == [
        {
            "rank": 1,
            "userId": bob.id,
            "nickname": "도감왕",
            "discoveredCatCount": 2,
            "uploadCount": 2,
        },
        {
            "rank": 1,
            "userId": charlie.id,
            "nickname": "동점자",
            "discoveredCatCount": 2,
            "uploadCount": 2,
        },
        {
            "rank": 3,
            "userId": alice.id,
            "nickname": "치즈집사",
            "discoveredCatCount": 1,
            "uploadCount": 3,
        },
        {
            "rank": 4,
            "userId": guest_ignored.id,
            "nickname": "새내기",
            "discoveredCatCount": 0,
            "uploadCount": 0,
        },
    ]

    assert body["byUploadCount"] == [
        {
            "rank": 1,
            "userId": alice.id,
            "nickname": "치즈집사",
            "discoveredCatCount": 1,
            "uploadCount": 3,
        },
        {
            "rank": 2,
            "userId": bob.id,
            "nickname": "도감왕",
            "discoveredCatCount": 2,
            "uploadCount": 2,
        },
        {
            "rank": 2,
            "userId": charlie.id,
            "nickname": "동점자",
            "discoveredCatCount": 2,
            "uploadCount": 2,
        },
        {
            "rank": 4,
            "userId": guest_ignored.id,
            "nickname": "새내기",
            "discoveredCatCount": 0,
            "uploadCount": 0,
        },
    ]


def test_ranking_returns_500_code_7_on_db_error(client, monkeypatch):
    monkeypatch.setattr(db, "db_list_rankings", lambda: None)

    response = client.get(URL)
    assert (response.status_code, response.json()) == (500, {"code": StatusCode.DATABASE_READ_FAILED})


def test_db_init_migrates_legacy_users_and_backfills_counts(tmp_path):
    legacy_db = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(legacy_db) as conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER NOT NULL PRIMARY KEY,
                google_sub TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL,
                nickname TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL
            ) STRICT;
            CREATE TABLE cats (
                cat_id INTEGER NOT NULL PRIMARY KEY,
                cat_name TEXT NOT NULL,
                species TEXT NOT NULL
            ) STRICT;
            CREATE TABLE images (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users (id),
                cat_id INTEGER NOT NULL REFERENCES cats (cat_id),
                ai_score REAL NOT NULL,
                location_id INTEGER NOT NULL,
                file_name TEXT NOT NULL UNIQUE,
                uploaded_at INTEGER NOT NULL
            ) STRICT;
            INSERT INTO users (id, google_sub, email, nickname, created_at)
            VALUES (1, 'sub-1', 'u1@knu.ac.kr', '기존유저', 1000);
            INSERT INTO cats (cat_id, cat_name, species)
            VALUES (1, '정문이', '고양이'), (2, '북문이', '고양이');
            INSERT INTO images (id, user_id, cat_id, ai_score, location_id, file_name, uploaded_at)
            VALUES
                (1, 1, 1, 0.9, 1, '1.jpg', 1001),
                (2, 1, 1, 0.9, 1, '2.jpg', 1002),
                (3, 1, 2, 0.9, 1, '3.jpg', 1003);
            """
        )

    assert db.db_init(legacy_db) is True
    user = db.db_get_user(1)
    assert user is not None
    assert (user.discovered_cat_count, user.upload_count) == (2, 3)

    # 마이그레이션 후에도 비로그인 이미지 저장 가능 확인
    assert save_photo(None, 1, "anon-after-migration.jpg").user_id is None

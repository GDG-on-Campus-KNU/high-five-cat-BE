import logging
import time
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import (
    REAL,
    CheckConstraint,
    Engine,
    ForeignKey,
    Index,
    Integer,
    Text,
    bindparam,
    create_engine,
    event,
    func,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..config import CAT_CATALOG, DB_PATH, StatusCode

logger = logging.getLogger(__name__)

def now() -> int:
    return int(time.time())


class Base(DeclarativeBase):
    type_annotation_map = {int: Integer, str: Text, float: REAL}


class User(Base):
    """
    구글 로그인만 하고 닉네임을 아직 안 정한 사람은 이 테이블에 없습니다!!
    그 사람은 google_sub와 email을 담은 임시 가입 토큰만 들고 있고,
    닉네임을 제출할 때만 db_create_user로 table에 생깁니다. 
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    google_sub: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str]
    nickname: Mapped[str] = mapped_column(Text(collation="NOCASE"), unique=True)
    discovered_cat_count: Mapped[int] = mapped_column(default=0, server_default="0")
    upload_count: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[int] = mapped_column(default=now)

    __table_args__ = (
        CheckConstraint(
            "nickname = trim(nickname) AND length(nickname) BETWEEN 2 AND 20",
            name="ck_users_nickname",
        ),
        Index("idx_users_discovered_cat_count", "discovered_cat_count", "upload_count", "id"),
        Index("idx_users_upload_count", "upload_count", "discovered_cat_count", "id"),
        {"sqlite_strict": True},
    )


class Cat(Base):
    """도감에 정식 등록된 고양이. 사진(images) 여러 장이 고양이 한 마리를 가리킨다 (N:1)."""

    __tablename__ = "cats"

    cat_id: Mapped[int] = mapped_column(primary_key=True)  # AI 서버가 주는 animalId와 같은 값
    cat_name: Mapped[str]
    species: Mapped[str]

    __table_args__ = ({"sqlite_strict": True},)


class Image(Base):
    __tablename__ = "images"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 로그인 없이 업로드한 사진은 user_id가 None이며, 공개 목록(image/list)에만 노출되고 개인 도감에는 포함되지 않는다.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # 업로드 API는 AI가 고양이를 판별하고 점수가 AI_MIN_PROBABILITY 이상인 사진만 저장한다.
    # 모르는 고양이 사진은 저장하지 않으므로 cat_id와 ai_score는 항상 값이 있다.
    cat_id: Mapped[int] = mapped_column(ForeignKey("cats.cat_id"))
    ai_score: Mapped[float]

    location_id: Mapped[int]
    file_name: Mapped[str] = mapped_column(unique=True)
    uploaded_at: Mapped[int] = mapped_column(default=now)

    __table_args__ = (
        Index("idx_images_uploaded_at", "uploaded_at"),  
        Index("idx_images_user_cat", "user_id", "cat_id"),  
        {"sqlite_strict": True},
    )


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _set_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor() # SQL실행하고 결과 한줄씩 읽어오는 객체
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.close()


def _migrate_nullable_image_user_id(connection) -> None:
    """기존 DB의 images.user_id가 NOT NULL인 경우 NULL 허용으로 마이그레이션한다."""
    columns = {row[1]: row for row in connection.exec_driver_sql("PRAGMA table_info(images)")}
    if "user_id" not in columns or columns["user_id"][3] == 0:
        return

    connection.exec_driver_sql(
        """
        CREATE TABLE images_new (
            id INTEGER NOT NULL PRIMARY KEY,
            user_id INTEGER REFERENCES users (id),
            cat_id INTEGER NOT NULL REFERENCES cats (cat_id),
            ai_score REAL NOT NULL,
            location_id INTEGER NOT NULL,
            file_name TEXT NOT NULL UNIQUE,
            uploaded_at INTEGER NOT NULL
        ) STRICT
        """
    )
    connection.exec_driver_sql(
        """
        INSERT INTO images_new (id, user_id, cat_id, ai_score, location_id, file_name, uploaded_at)
        SELECT id, user_id, cat_id, ai_score, location_id, file_name, uploaded_at FROM images
        """
    )
    connection.exec_driver_sql("DROP TABLE images")
    connection.exec_driver_sql("ALTER TABLE images_new RENAME TO images")
    connection.exec_driver_sql("CREATE INDEX idx_images_uploaded_at ON images (uploaded_at)")
    connection.exec_driver_sql("CREATE INDEX idx_images_user_cat ON images (user_id, cat_id)")


def _migrate_user_ranking_counts(connection) -> None:
    """기존 DB의 users 테이블에 랭킹 집계 컬럼이 없으면 추가하고 기존 images 기록으로 채운다."""
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(users)")}
    migrated = False
    if "discovered_cat_count" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN discovered_cat_count INTEGER NOT NULL DEFAULT 0"
        )
        migrated = True
    if "upload_count" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN upload_count INTEGER NOT NULL DEFAULT 0"
        )
        migrated = True

    if migrated:
        connection.exec_driver_sql(
            """
            UPDATE users
            SET
                discovered_cat_count = (
                    SELECT COUNT(DISTINCT cat_id) FROM images WHERE images.user_id = users.id
                ),
                upload_count = (
                    SELECT COUNT(*) FROM images WHERE images.user_id = users.id
                )
            """
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS idx_users_discovered_cat_count "
            "ON users (discovered_cat_count, upload_count, id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS idx_users_upload_count "
            "ON users (upload_count, discovered_cat_count, id)"
        )


def db_init(db_path: Path = DB_PATH) -> bool:
    global _engine, _session_factory

    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(f"sqlite:///{db_path}")
        event.listen(engine, "connect", _set_pragmas)

        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode = WAL")

        with engine.begin() as connection:
            Base.metadata.create_all(connection)
            _migrate_nullable_image_user_id(connection)
            _migrate_user_ranking_counts(connection)
            seed_cats = insert(Cat)
            connection.execute(
                seed_cats.on_conflict_do_update(
                    index_elements=[Cat.cat_id],
                    set_={"cat_name": seed_cats.excluded.cat_name},
                ),
                [
                    {"cat_id": cat_id, "cat_name": name, "species": "고양이"}
                    for cat_id, name in CAT_CATALOG.items()
                ],
            )

    except (OSError, SQLAlchemyError):
        logger.exception("Failed to initialize database")
        return False

    if _engine is not None:
        _engine.dispose()

    _engine = engine
    _session_factory = sessionmaker(engine, expire_on_commit=False)
    return True


def _session() -> Session:
    if _session_factory is None:
        raise RuntimeError("db_init() must be called first")

    return _session_factory()


def db_verify_reference_ids(
    location_ids: Iterable[int], cat_ids: Iterable[int] | None = None
) -> None:
    # location_id, cat_id가 정적 파일에 모두 있는지 검사
    with _session() as session:
        used_locations = set(session.scalars(select(Image.location_id).distinct()))
        missing_locations = used_locations - set(location_ids)

        missing_cats: set[int] = set()
        # cat_ids를 전달한 호출에만 해당 목록의 고양이 ID를 검사한다.
        if cat_ids is not None:
            used_cats = set(session.scalars(select(Image.cat_id).distinct()))
            missing_cats = used_cats - set(cat_ids)

    if missing_locations or missing_cats:
        raise RuntimeError(
            f"Unknown ids in database: locations={missing_locations}, cats={missing_cats}"
        )

# USER 
def db_get_user_by_google_sub(google_sub: str) -> User | None:
    """구글 로그인 직후 호출. None이면 임시 가입 토큰을 발급한다."""
    with _session() as session:
        return session.scalar(select(User).where(User.google_sub == google_sub))


def db_get_user(user_id: int) -> User | None:
    with _session() as session:
        return session.get(User, user_id)


def db_create_user(google_sub: str, email: str, nickname: str) -> User | StatusCode:
    """닉네임 제출 시 호출 (임시 가입 토큰에서 google_sub, email을 꺼내서
    """
    nickname = nickname.strip()
    if not 2 <= len(nickname) <= 20:
        return StatusCode.INVALID_NICKNAME

    with _session() as session:
        user = User(google_sub=google_sub, email=email, nickname=nickname)
        session.add(user)
        try:
            session.commit()

        except IntegrityError:
            session.rollback()
            existing = session.scalar(select(User).where(User.google_sub == google_sub))
            if existing is not None:
                return existing

            if session.scalar(select(User.id).where(User.nickname == nickname)):
                return StatusCode.NICKNAME_DUPLICATED

            return StatusCode.INVALID_NICKNAME

        return user


def db_cat_exists(cat_id: int) -> bool | None:
    try:
        with _session() as session:
            return session.get(Cat, cat_id) is not None
    except SQLAlchemyError:
        logger.exception("Failed to check whether a cat is registered")
        return None


# Image 
def db_save_image(
    *,
    user_id: int | None,
    location_id: int,
    file_name: str,
    cat_id: int,
    ai_score: float,
    uploaded_at: int | None = None,
) -> Image | None:
    image = Image(
        user_id=user_id,
        location_id=location_id,
        file_name=file_name,
        cat_id=cat_id,
        ai_score=ai_score,
        uploaded_at=uploaded_at if uploaded_at is not None else now(),
    )
    try:
        with _session() as session, session.begin():
            already_discovered = (
                user_id is not None
                and session.scalar(
                    select(1).where(Image.user_id == user_id, Image.cat_id == cat_id).limit(1)
                )
                is not None
            )
            session.add(image)
            if user_id is not None:
                values = {"upload_count": User.upload_count + 1}
                if not already_discovered:
                    values["discovered_cat_count"] = User.discovered_cat_count + 1
                session.execute(update(User).where(User.id == user_id).values(**values))

    except SQLAlchemyError:
        logger.exception("Failed to save image metadata")
        return None

    return image


def db_get_image(image_id: int) -> Image | None:
    with _session() as session:
        return session.get(Image, image_id)


_images = Image.__table__.c
_cats = Cat.__table__.c
_LIST_IMAGES = (
    select(_images.id, _images.uploaded_at, _images.location_id, _images.cat_id, _cats.cat_name)
    .join(Cat.__table__, _images.cat_id == _cats.cat_id)
    .where(_images.uploaded_at >= bindparam("since"))
    .order_by(_images.uploaded_at.desc(), _images.id.desc())
)


def db_list_images(*, since: int) -> list[tuple[int, int, int, int, str]] | None:
    try:
        with _session() as session:
            return [
                (image_id, uploaded_at, location_id, cat_id, cat_name)
                for image_id, uploaded_at, location_id, cat_id, cat_name in session.execute(
                    _LIST_IMAGES, {"since": since}
                )
            ]
    except SQLAlchemyError:
        logger.exception("Failed to list images")
        return None


def db_get_image_path(image_id: int, *, since: int) -> str | StatusCode | None:
    if image_id > 2 ** 63 - 1:
        return None

    stmt = select(Image.file_name).where(Image.id == image_id, Image.uploaded_at >= since)
    try:
        with _session() as session:
            return session.scalar(stmt)
    except SQLAlchemyError:
        logger.exception("Failed to look up image path")
        return StatusCode.DATABASE_READ_FAILED


def db_list_dex(user_id: int) -> dict[int, tuple[int, int]]:
    """내 도감: {cat_id: (처음 발견한 시각, 사진 수)}.

    결과를 cats.json 목록과 합쳐서, 있으면 '발견', 없으면 실루엣으로 보여준다.
    """
    stmt = (
        select(Image.cat_id, func.min(Image.uploaded_at), func.count())
        .where(Image.user_id == user_id)
        .group_by(Image.cat_id)
    )
    with _session() as session:
        return {cat_id: (first_seen, count) for cat_id, first_seen, count in session.execute(stmt)}


def db_list_cat_images(user_id: int, cat_id: int) -> list[Image]:
    """도감 상세: 특정 고양이의 내 사진"""
    stmt = (
        select(Image)
        .where(Image.user_id == user_id, Image.cat_id == cat_id)
        .order_by(Image.uploaded_at.desc(), Image.id.desc())
    )
    with _session() as session:
        return list(session.scalars(stmt))


_ENCYCLOPEDIA_IMAGE_PATH = (
    select(_images.file_name)
    .join(Cat.__table__, _images.cat_id == _cats.cat_id)
    .where(_images.id == bindparam("image_id"), _images.user_id == bindparam("user_id"))
)
_LIST_ENCYCLOPEDIA = (
    select(
        _cats.cat_id, _cats.cat_name, _cats.species,
        _images.id, _images.uploaded_at, _images.location_id,
    )
    .select_from(Cat.__table__)
    .outerjoin(
        Image.__table__,
        (_images.cat_id == _cats.cat_id) & (_images.user_id == bindparam("user_id")),
    )
    .order_by(_cats.cat_id, _images.uploaded_at.desc(), _images.id.desc())
)


def db_get_encyclopedia_image_path(image_id: int, user_id: int) -> str | None:
    with _session() as session:
        return session.scalar(_ENCYCLOPEDIA_IMAGE_PATH, {"image_id": image_id, "user_id": user_id})


def db_list_encyclopedia(
    user_id: int,
) -> list[tuple[int, str, str, int | None, int | None, int | None]]:
    """내 도감 목록: 정식 등록 고양이 전체와 내가 찍은 사진 (미발견 고양이 포함).

    고양이 ID 오름차순, 같은 고양이 안에서는 최신 사진부터 (시각이 같으면 사진 ID가 큰 것부터).
    """
    with _session() as session:
        return [tuple(row) for row in session.execute(_LIST_ENCYCLOPEDIA, {"user_id": user_id})]


_users = User.__table__.c
_LIST_RANKING_BY_DISCOVERED = (
    select(_users.id, _users.nickname, _users.discovered_cat_count, _users.upload_count)
    .order_by(_users.discovered_cat_count.desc(), _users.upload_count.desc(), _users.id.asc())
)
_LIST_RANKING_BY_UPLOADS = (
    select(_users.id, _users.nickname, _users.discovered_cat_count, _users.upload_count)
    .order_by(_users.upload_count.desc(), _users.discovered_cat_count.desc(), _users.id.asc())
)


def db_list_rankings() -> (
    tuple[list[tuple[int, str, int, int]], list[tuple[int, str, int, int]]] | None
):
    """전체 계정 랭킹을 (도감 달성도순, 누적 업로드 횟수순)으로 반환한다."""
    try:
        with _session() as session:
            by_discovered = [tuple(row) for row in session.execute(_LIST_RANKING_BY_DISCOVERED)]
            by_uploads = [tuple(row) for row in session.execute(_LIST_RANKING_BY_UPLOADS)]
            return by_discovered, by_uploads
    except SQLAlchemyError:
        logger.exception("Failed to list rankings")
        return None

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
    create_engine,
    event,
    func,
    select,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from ..config import DB_PATH, StatusCode

logger = logging.getLogger(__name__)

REVIEW_MATCHED = "matched"  # AI가 등록된 고양이로 판별 (cat_id 있음)
REVIEW_PENDING = "pending"  # AI 점수가 낮아 운영자 확인 대기 (cat_id 없음)
REVIEW_REJECTED = "rejected"  # 운영자가 확인 후 등록하지 않기로 함 (cat_id 없음)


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
    created_at: Mapped[int] = mapped_column(default=now)

    __table_args__ = (
        CheckConstraint(
            "nickname = trim(nickname) AND length(nickname) BETWEEN 2 AND 20",
            name="ck_users_nickname",
        ),
        {"sqlite_strict": True},
    )


class Image(Base):
    __tablename__ = "images"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id")) #로그인한 유저만 업로드 가능 -> users.id 항상존재
    cat_id: Mapped[int | None]
    review_status: Mapped[str]
    # 모르는 고양이 기준값을 정할 근거로 사용
    # 맞힌 사진의 점수 분포도 봐야 하므로 pending 테이블뿐 아니라 모든 사진에 필요하다고 판단
    ai_score: Mapped[float | None]

    location_id: Mapped[int]
    file_name: Mapped[str] = mapped_column(unique=True)
    uploaded_at: Mapped[int] = mapped_column(default=now)

    __table_args__ = (
        CheckConstraint(
            f"review_status IN ('{REVIEW_MATCHED}', '{REVIEW_PENDING}', '{REVIEW_REJECTED}')",
            name="ck_images_review_status",
        ),
        CheckConstraint(
            f"(review_status = '{REVIEW_MATCHED}') = (cat_id IS NOT NULL)",
            name="ck_images_status_cat",
        ),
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


def db_init(db_path: Path = DB_PATH) -> bool:
    global _engine, _session_factory

    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(f"sqlite:///{db_path}")
        event.listen(engine, "connect", _set_pragmas)

        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA journal_mode = WAL")

        Base.metadata.create_all(engine)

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
        # cat_ids가 None이면 고양이 검사는 건너뛴다 (cats.json이 생기기 전)
        if cat_ids is not None:
            used_cats = set(
                session.scalars(
                    select(Image.cat_id).where(Image.cat_id.is_not(None)).distinct()
                )
            )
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
    with _session() as session:
        user = User(google_sub=google_sub, email=email, nickname=nickname.strip())
        session.add(user)
        try:
            session.commit()

        except IntegrityError:
            session.rollback()
            existing = session.scalar(select(User).where(User.google_sub == google_sub))
            if existing is not None:
                return existing

            if session.scalar(select(User.id).where(User.nickname == nickname.strip())):
                return StatusCode.NICKNAME_DUPLICATED

            return StatusCode.INVALID_NICKNAME

        return user


# Image 
def db_save_image(
    *,
    user_id: int,
    location_id: int,
    file_name: str,
    cat_id: int | None,
    ai_score: float | None,
) -> Image | None:
    image = Image(
        user_id=user_id,
        location_id=location_id,
        file_name=file_name,
        cat_id=cat_id,
        review_status=REVIEW_MATCHED if cat_id is not None else REVIEW_PENDING,
        ai_score=ai_score,
    )
    try:
        with _session() as session, session.begin():
            session.add(image)

    except SQLAlchemyError:
        logger.exception("Failed to save image metadata")
        return None

    return image


def db_get_image(image_id: int) -> Image | None:
    with _session() as session:
        return session.get(Image, image_id)


def db_list_dex(user_id: int) -> dict[int, tuple[int, int]]:
    """내 도감: {cat_id: (처음 발견한 시각, 사진 수)}.

    결과를 cats.json 목록과 합쳐서, 있으면 '발견', 없으면 실루엣으로 보여준다.
    """
    stmt = (
        select(Image.cat_id, func.min(Image.uploaded_at), func.count())
        .where(Image.user_id == user_id, Image.cat_id.is_not(None))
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


def db_list_recent_images(since: int) -> list[tuple[Image, str]]:
    stmt = (
        select(Image, User.nickname)
        .join(User, Image.user_id == User.id)
        # pending(모르는 고양이)도 "미확인 고양이"로 보여주고, rejected만 뺀다.
        .where(Image.uploaded_at >= since, Image.review_status != REVIEW_REJECTED)
        .order_by(Image.uploaded_at.desc(), Image.id.desc())
    )
    with _session() as session:
        return [(image, nickname) for image, nickname in session.execute(stmt)]


# 운영진 검토 
def db_list_pending_images() -> list[Image]:
    """운영자 검토 대기 목록, 오래된 순"""
    stmt = (
        select(Image)
        .where(Image.review_status == REVIEW_PENDING)
        .order_by(Image.uploaded_at, Image.id)
    )
    with _session() as session:
        return list(session.scalars(stmt))


def db_review_image(image_id: int, cat_id: int | None) -> bool:
    """pending 사진을 처리. cat_id가 있으면 matched, None이면 rejected.
    """
    with _session() as session, session.begin():
        image = session.get(Image, image_id)
        if image is None or image.review_status != REVIEW_PENDING:
            return False

        image.cat_id = cat_id
        image.review_status = REVIEW_MATCHED if cat_id is not None else REVIEW_REJECTED

    return True

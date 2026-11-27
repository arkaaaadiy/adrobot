from sqlalchemy import JSON, Integer, String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.engine import URL

from .config import DB_PATH

engine = create_engine(URL.create("sqlite", database=str(DB_PATH)),
                       connect_args={"check_same_thread": False, "timeout": 60})
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Flow(Base):
    __tablename__ = "flows"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(index=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String)
    schema: Mapped[str] = mapped_column(String)
    revision: Mapped[int] = mapped_column(Integer)
    # Map offer ID to its published or working {share, state}. A missing ID is removed.
    published: Mapped[dict] = mapped_column(JSON)
    working: Mapped[dict] = mapped_column(JSON)
    names: Mapped[dict] = mapped_column(JSON)
    archive: Mapped[list] = mapped_column(JSON)
    pins: Mapped[list] = mapped_column(JSON)
    saved_pins: Mapped[list] = mapped_column(JSON)


class DemoCampaign(Base):
    __tablename__ = "demo_campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)


class DemoStream(Base):
    __tablename__ = "demo_streams"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(index=True)
    payload: Mapped[dict] = mapped_column(JSON)

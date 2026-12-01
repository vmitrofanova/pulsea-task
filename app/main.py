import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import initialize_database, make_engine
from app.models import Client, Membership, Plan, Visit
from app.schemas import (
    MAX_SQLITE_ID,
    ClientCreate,
    ClientDetail,
    ClientResponse,
    MembershipCreate,
    MembershipResponse,
    PlanResponse,
    VisitCreated,
    VisitResponse,
    normalize_phone,
)


def get_now() -> datetime:
    return datetime.now(timezone.utc)


def get_session(request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        yield session


def get_write_session(request: Request):
    # Reserve SQLite's writer lock BEFORE reading business state. Competing
    # purchases/visits wait, then see the previous writer's committed changes.
    # A dedicated connection allows BEGIN IMMEDIATE instead of the default BEGIN.
    engine = request.app.state.engine
    with engine.connect() as connection:
        connection.info["write_transaction"] = True
        try:
            with Session(bind=connection, expire_on_commit=False) as session:
                session.connection()
                yield session
        finally:
            connection.info.pop("write_transaction", None)


ReadSession = Annotated[Session, Depends(get_session)]
WriteSession = Annotated[Session, Depends(get_write_session)]
Now = Annotated[datetime, Depends(get_now)]
ClientID = Annotated[int, Path(gt=0, le=MAX_SQLITE_ID)]


def require_client(session: Session, client_id: int) -> Client:
    client = session.get(Client, client_id)
    if client is None:
        raise HTTPException(404, "Клиент не найден")
    return client


def active_membership(session: Session, client_id: int, now: datetime):
    return session.scalar(
        select(Membership).where(
            Membership.client_id == client_id,
            Membership.purchased_at <= now,
            Membership.expires_at > now,
            or_(
                Membership.remaining_lessons.is_(None), Membership.remaining_lessons > 0
            ),
        )
    )


def create_app(database_url: str | None = None) -> FastAPI:
    engine = make_engine(
        database_url or os.getenv("DATABASE_URL", "sqlite:///./pulsea.db")
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        initialize_database(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Pulsea — абонементы фитнес-клуба", lifespan=lifespan)
    app.state.engine = engine

    @app.get("/plans", response_model=list[PlanResponse])
    def list_plans(session: ReadSession):
        return session.scalars(select(Plan).order_by(Plan.id)).all()

    @app.post("/clients", response_model=ClientResponse, status_code=201)
    def create_client(body: ClientCreate, session: WriteSession):
        client = Client(name=body.name, phone=body.phone)
        session.add(client)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                409, "Клиент с таким телефоном уже существует"
            ) from None
        return client

    @app.get("/clients", response_model=list[ClientResponse])
    def search_clients(
        session: ReadSession, phone: Annotated[str, Query(max_length=64)]
    ):
        try:
            normalized = normalize_phone(phone)
        except ValueError as exc:
            # Use FastAPI's standard validation response, including query location.
            raise RequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("query", "phone"),
                        "msg": str(exc),
                        "input": phone,
                    }
                ]
            ) from exc
        return session.scalars(select(Client).where(Client.phone == normalized)).all()

    @app.get("/clients/{client_id}", response_model=ClientDetail)
    def get_client(client_id: ClientID, session: ReadSession, now: Now):
        client = require_client(session, client_id)
        membership = active_membership(session, client_id, now)
        return ClientDetail(
            **ClientResponse.model_validate(client).model_dump(),
            active_membership=membership,
        )

    @app.post(
        "/clients/{client_id}/memberships",
        response_model=MembershipResponse,
        status_code=201,
    )
    def buy_membership(
        client_id: ClientID, body: MembershipCreate, session: WriteSession, now: Now
    ):
        require_client(session, client_id)
        plan = session.get(Plan, body.plan_id)
        if plan is None:
            raise HTTPException(404, "Тариф не найден")
        if active_membership(session, client_id, now) is not None:
            raise HTTPException(409, "У клиента уже есть активный абонемент")
        membership = Membership(
            client_id=client_id,
            plan_id=plan.id,
            purchased_at=now,
            expires_at=now + timedelta(days=plan.days),
            remaining_lessons=plan.lessons,
        )
        session.add(membership)
        session.commit()
        return membership

    @app.post(
        "/clients/{client_id}/visits", response_model=VisitCreated, status_code=201
    )
    def register_visit(client_id: ClientID, session: WriteSession, now: Now):
        require_client(session, client_id)
        membership = active_membership(session, client_id, now)
        if membership is None:
            raise HTTPException(400, "Нет активного абонемента")
        if membership.remaining_lessons is not None:
            membership.remaining_lessons -= 1
        visit = Visit(client_id=client_id, membership_id=membership.id, visited_at=now)
        session.add(visit)
        session.commit()
        return VisitCreated(
            **VisitResponse.model_validate(visit).model_dump(),
            remaining_lessons=membership.remaining_lessons,
        )

    @app.get("/clients/{client_id}/visits", response_model=list[VisitResponse])
    def list_visits(client_id: ClientID, session: ReadSession):
        require_client(session, client_id)
        return session.scalars(
            select(Visit)
            .where(Visit.client_id == client_id)
            .order_by(Visit.visited_at.desc(), Visit.id.desc())
        ).all()

    return app

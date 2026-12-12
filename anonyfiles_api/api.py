# anonyfiles_api/api.py

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address

from .auth import require_api_key
from .core_config import (
    DEFAULT_RATE_LIMIT,
    JOBS_DIR,
    AppConfig,
    clear_request_context,
    logger,
    set_request_context,
)
from .job_queue import JobQueue
from .retention import run_purge_loop
from .routers import (
    anonymization,
    deanonymization,
    files,
    health,
    jobs,
    websocket_status,
)

# Plus besoin d'importer load_config_api_safe depuis anonyfiles_cli.main
# CLI_MODULE_PATH = Path(__file__).resolve().parent.parent / "anonyfiles_cli"
# if str(CLI_MODULE_PATH) not in sys.path:
#     sys.path.append(str(CLI_MODULE_PATH))
# from anonyfiles_cli.main import load_config_api_safe # Supprimer cet import

limiter = Limiter(key_func=get_remote_address, default_limits=[DEFAULT_RATE_LIMIT])
# Instanciation de la configuration au niveau module pour être disponible pour les middleware
app_config = AppConfig()
JOBS_DIR.mkdir(exist_ok=True)


async def _start_runtime(fastapi_app: FastAPI) -> None:
    try:
        # Chargement de la configuration via Pydantic
        # La validation stricte assure que si le YAML est invalide ou corrompu, l'app crashera (Fail Fast)
        logger.info(
            "Validation de la configuration de l'application (chargée au démarrage)..."
        )
        # app_config est déjà instancié globalement

        # Stocker l'objet config typé (ou convertir en dict si le reste du code attend un dict)
        # Pour compatibilité immédiate avec le code existant qui attend souvent un dict :
        fastapi_app.state.settings = app_config
        fastapi_app.state.BASE_CONFIG = app_config.model_dump(exclude={"api_key"})

        logger.info("Configuration validée avec succès via Pydantic Settings.")
        if app_config.debug:
            logger.info("Mode DEBUG activé via la configuration.")

        fastapi_app.state.job_queue = JobQueue(
            worker_count=app_config.job_worker_count,
            timeout_seconds=app_config.job_timeout_seconds,
            retry_attempts=app_config.job_retry_attempts,
        )
        await fastapi_app.state.job_queue.start()

        # Démarrage de la purge périodique des jobs expirés (confidentialité).
        fastapi_app.state.purge_stop_event = asyncio.Event()
        fastapi_app.state.purge_task = asyncio.create_task(
            run_purge_loop(
                jobs_dir=JOBS_DIR,
                max_age_seconds=app_config.job_retention_hours * 3600,
                interval_seconds=app_config.job_purge_interval_minutes * 60,
                stop_event=fastapi_app.state.purge_stop_event,
                get_active_job_ids=fastapi_app.state.job_queue.active_job_ids,
            )
        )

    except Exception as e:
        logger.critical(
            f"ÉCHEC CRITIQUE: Configuration invalide. L'application ne peut pas démarrer.\nErreur: {e}",
            exc_info=True,
        )
        # On relève l'exception pour stopper Uvicorn (Fail Fast)
        await _stop_runtime(fastapi_app)
        raise


async def _stop_runtime(fastapi_app: FastAPI) -> None:
    """Arrête proprement la file de jobs et la tâche de purge."""
    job_queue = getattr(fastapi_app.state, "job_queue", None)
    if job_queue is not None:
        await job_queue.stop(timeout_seconds=5)

    stop_event = getattr(fastapi_app.state, "purge_stop_event", None)
    task = getattr(fastapi_app.state, "purge_task", None)
    if stop_event is not None:
        stop_event.set()
    if task is not None:
        try:
            await asyncio.wait_for(task, timeout=5)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
        except Exception as exc:
            logger.warning(f"Arrêt de la tâche de purge: {exc}")


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    await _start_runtime(fastapi_app)
    try:
        yield
    finally:
        await _stop_runtime(fastapi_app)


app = FastAPI(root_path="/api", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """
    Gestionnaire global pour capturer les erreurs inattendues (500)
    et retourner une réponse JSON propre sans fuiter la stacktrace.
    """
    logger.error(
        f"ERREUR INTERNE NON GÉRÉE sur {request.method} {request.url.path}: {exc}",
        exc_info=True,
    )
    return JSONResponse(
        status_code=500,
        content={
            "status": "error",
            "message": "Une erreur interne est survenue. Consultez les logs serveur.",
        },
    )


# Middleware pour renseigner le contexte de logging
@app.middleware("http")
async def add_logging_context(request: Request, call_next):
    set_request_context(
        request.url.path, request.client.host if request.client else "unknown"
    )
    try:
        response = await call_next(request)
    finally:
        clear_request_context()
    return response


# Le reste du fichier (middleware, inclusion des routeurs, endpoint racine)
# Gestion des origines CORS
origins = (
    [o.strip() for o in app_config.cors_origins.split(",")]
    if app_config.cors_origins
    else []
)
if not origins:
    origins = [
        "http://localhost:3000",
        "http://localhost:5173",
        "tauri://localhost",
        "http://tauri.localhost",
    ]  # Restrictif par défaut

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

protected_dependencies = [Depends(require_api_key)]

app.include_router(anonymization.router, dependencies=protected_dependencies)
app.include_router(deanonymization.router, dependencies=protected_dependencies)
app.include_router(files.router, dependencies=protected_dependencies)
app.include_router(jobs.router, dependencies=protected_dependencies)
app.include_router(health.router)
app.include_router(websocket_status.router)


@app.get("/", tags=["Racine"])
async def read_root():
    return {"message": "Bienvenue à l'API Anonyfiles"}


if __name__ == "__main__":
    import os

    import uvicorn

    # SÉCURITÉ : Par défaut 127.0.0.1 (local uniquement).
    # Docker passera HOST=0.0.0.0 via les variables d'environnement.
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))

    uvicorn.run(app, host=host, port=port)

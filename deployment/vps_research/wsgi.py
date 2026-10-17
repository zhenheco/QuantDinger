"""Research deployment WSGI factory; general API entrypoints remain unchanged."""

from app import create_app

from deployment.vps_research.guard import install_research_guard


def create_research_app():
    application = create_app()
    install_research_guard(application)
    return application


app = create_research_app()

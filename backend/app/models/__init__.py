"""Register all Dayboard ORM tables on the shared metadata."""

from app.models import conversations as conversations
from app.models import identity as identity
from app.models import reminders as reminders
from app.models import runs as runs
from app.models import scheduling as scheduling
from app.models import voice as voice
from app.models.base import Base as Base

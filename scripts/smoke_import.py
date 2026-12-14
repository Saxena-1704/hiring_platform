import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app
from app.database import create_db_engine
from app.config import get_settings

print('app', app.title)
print('engine', type(create_db_engine(get_settings())).__name__)

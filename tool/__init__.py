"""项目独立开发工具，不参与比赛默认启动。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(__file__).resolve().parent / "data"

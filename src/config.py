"""
数据库配置管理（MySQL）
"""
import os
from typing import Optional
from dotenv import load_dotenv

load_dotenv()


class DatabaseConfig:
    """MySQL 数据库配置类"""

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None
    ):
        self.host = host or os.getenv("DB_HOST", "localhost")
        self.port = port or int(os.getenv("DB_PORT", "3306"))
        self.database = database or os.getenv("DB_NAME", "nl2sql")
        self.username = username or os.getenv("DB_USERNAME", "root")
        self.password = password or os.getenv("DB_PASSWORD", "")

    def get_connection_string(self) -> str:
        """获取连接串（脱敏场景可另行处理）"""
        return f"{self.username}@{self.host}:{self.port}/{self.database}"

    def validate(self) -> bool:
        """验证配置是否完整"""
        return all([self.host, self.port, self.database,
                    self.username, self.password])

from models import db
from app import app


def init_db():
    with app.app_context():
        db.create_all()


if __name__ == '__main__':
    init_db()
    print("数据库初始化完成!")
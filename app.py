from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file
from flask_login import LoginManager, login_user, login_required, logout_user, current_user
from functools import wraps
from models import db, User, Medicine, Batch, HistoryLog, Category
from datetime import datetime, timedelta
import json, io, openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///medicine_management.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated_function(*args, **kwargs):
        if not current_user.is_admin:
            flash('需要管理员权限', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


def format_changes(changes_str):
    import json
    try:
        obj = json.loads(changes_str)
        return json.dumps(obj, ensure_ascii=False, indent=2)
    except:
        return changes_str


def tojson_utf8(value):
    import json
    return json.dumps(value, ensure_ascii=False)


app.jinja_env.filters['format_changes'] = format_changes
app.jinja_env.filters['tojson_utf8'] = tojson_utf8


def log_history(action, table_name, record_id, changes=None):
    if current_user.is_authenticated:
        history = HistoryLog(
            action=action,
            table_name=table_name,
            record_id=record_id,
            changes=json.dumps(changes, ensure_ascii=False) if changes else None,
            user_id=current_user.id
        )
        db.session.add(history)
        db.session.commit()


# ─── 初始化测试数据 ─────────────────────────────────
@app.route('/init')
def init_db():
    if Medicine.query.count() > 0:
        return '数据已存在，直接访问首页即可'
    user = User(username='fengge', email='123456789@qq.com', is_admin=True)
    user.set_password('123456')
    db.session.add(user)
    db.session.commit()  # commit user first to get user.id

    categories = ['处方', '非处方', '抗生素', '中药', '其他']
    for cat_name in categories:
        if not Category.query.filter_by(name=cat_name).first():
            db.session.add(Category(name=cat_name))
    db.session.commit()

    # 添加测试药品和批次
    now = datetime.now().date()
    test_data = [
        {'name': '布洛芬', 'category': '处方', 'price': 100.0, 'manufacturer': '西安邮电大学', 'batches': [
            {'expiry': now + timedelta(days=15), 'stock': 100},
            {'expiry': now + timedelta(days=1095), 'stock': 200},
        ]},
        {'name': '999感冒灵', 'category': '非处方', 'price': 10.0, 'manufacturer': '西安邮电大学', 'batches': [
            {'expiry': now + timedelta(days=20), 'stock': 100},
        ]},
        {'name': '阿莫西林', 'category': '抗生素', 'price': 25.0, 'manufacturer': '华北制药', 'batches': [
            {'expiry': now + timedelta(days=7), 'stock': 5},
            {'expiry': now + timedelta(days=365), 'stock': 50},
        ]},
        {'name': '板蓝根', 'category': '中药', 'price': 15.0, 'manufacturer': '北京同仁堂', 'batches': [
            {'expiry': now + timedelta(days=3), 'stock': 2},
        ]},
        {'name': '碘伏', 'category': '其他', 'price': 2.0, 'manufacturer': '某厂商', 'batches': [
            {'expiry': now + timedelta(days=25), 'stock': 50},
        ]},
        {'name': '酒精', 'category': '其他', 'price': 3.0, 'manufacturer': '某厂商', 'batches': [
            {'expiry': now + timedelta(days=1095), 'stock': 32},
        ]},
    ]

    for idx, item in enumerate(test_data):
        print(f"[INIT] Creating medicine {idx+1}: {item['name']}")
        med = Medicine(name=item['name'], category=item['category'],
                      price=item['price'], manufacturer=item['manufacturer'],
                      created_by=user.id)
        db.session.add(med)
        db.session.flush()
        print(f"[INIT] Medicine {med.name} created with id={med.id}")
        for j, b in enumerate(item['batches']):
            batch = Batch(medicine_id=med.id, expiry_date=b['expiry'], stock_quantity=b['stock'], created_by=user.id)
            db.session.add(batch)
            print(f"[INIT]   Batch {j+1} added for medicine {med.id}")
        db.session.commit()  # commit each medicine with its batches
        print(f"[INIT] Committed medicine {med.name}")

    flash('测试数据初始化成功！', 'success')
    login_user(user)
    return redirect(url_for('index'))


# ─── 首页（批次视图）──────────────────────────────────

@app.route('/')
@login_required
def index():
    batches = Batch.query.order_by(Batch.expiry_date.asc()).all()
    now = datetime.now().date()
    thirty_days = now + timedelta(days=30)
    seven_days = now + timedelta(days=7)
    three_months = now + timedelta(days=90)
    return render_template('index.html', batches=batches, now=now,
                           thirty_days=thirty_days, seven_days=seven_days, three_months=three_months)


# ─── 仪表盘 ───────────────────────────────────────

@app.route('/dashboard')
@login_required
def dashboard():
    batches = Batch.query.all()
    medicines = Medicine.query.all()
    now = datetime.now().date()
    thirty_days = now + timedelta(days=30)
    seven_days = now + timedelta(days=7)
    three_months = now + timedelta(days=90)

    # 统计每个药品的总库存
    medicine_stock = {}
    for b in batches:
        mid = b.medicine_id
        medicine_stock[mid] = medicine_stock.get(mid, 0) + b.stock_quantity

    # 低库存（某个药品种类总库存 < 10）
    low_stock_batches = [b for b in batches if b.stock_quantity < 10]

    # 过期预警批次
    near_expiry_batches = [b for b in batches if b.expiry_date <= thirty_days]

    total = len(medicines)
    total_batches = len(batches)
    total_ops = HistoryLog.query.count()

    all_cats = db.session.query(Medicine.category).distinct().all()
    dash_categories = []
    for c in all_cats:
        if c[0]:
            count = Medicine.query.filter_by(category=c[0]).count()
            dash_categories.append({'name': c[0], 'medicine_count': count})

    # 图表数据
    medicine_names = [m.name for m in medicines]
    medicine_stocks = [medicine_stock.get(m.id, 0) for m in medicines]

    return render_template('dashboard.html',
                           total=total,
                           total_batches=total_batches,
                           low_stock_count=len(low_stock_batches),
                           near_expiry_count=len(near_expiry_batches),
                           total_ops=total_ops,
                           low_stock=low_stock_batches[:5],
                           near_expiry=near_expiry_batches[:5],
                           categories=dash_categories,
                           now=now, thirty_days=thirty_days,
                           seven_days=seven_days, three_months=three_months,
                           medicine_names=medicine_names,
                           medicine_stocks=medicine_stocks,
                           category_names=[c['name'] for c in dash_categories],
                           category_counts=[c['medicine_count'] for c in dash_categories])


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            login_user(user)
            flash('登录成功!', 'success')
            return redirect(url_for('dashboard' if user.is_admin else 'index'))
        else:
            flash('用户名或密码错误!', 'danger')

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        admin_key = request.form.get('admin_key')

        if admin_key != 'Dj041029':
            flash('管理员密钥错误!', 'danger')
            return render_template('register.html')

        import re
        if len(password) < 8:
            flash('密码长度至少8位!', 'danger')
            return render_template('register.html')
        if not re.search(r'[A-Z]', password):
            flash('密码必须包含大写字母!', 'danger')
            return render_template('register.html')
        if not re.search(r'[a-z]', password):
            flash('密码必须包含小写字母!', 'danger')
            return render_template('register.html')
        if not re.search(r'\d', password):
            flash('密码必须包含数字!', 'danger')
            return render_template('register.html')
        if not re.search(r'[!@#$%^&*(),.?":{}|<>]', password):
            flash('密码必须包含符号!', 'danger')
            return render_template('register.html')

        if password != confirm_password:
            flash('密码不匹配!', 'danger')
            return render_template('register.html')

        if User.query.filter_by(username=username).first():
            flash('用户名已存在!', 'danger')
            return render_template('register.html')

        if User.query.filter_by(email=email).first():
            flash('邮箱已存在!', 'danger')
            return render_template('register.html')

        is_first = User.query.count() == 0
        user = User(username=username, email=email, is_admin=is_first)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash('注册成功，请登录!', 'success')
        return redirect(url_for('login'))

    return render_template('register.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('您已成功退出登录!', 'info')
    return redirect(url_for('login'))


# ─── 药品管理 ───────────────────────────────────

@app.route('/add_medicine', methods=['GET', 'POST'])
@login_required
def add_medicine():
    """添加药品种类（同时可入库第一批）"""
    categories = Category.query.all()

    if request.method == 'POST':
        name = request.form.get('name')
        category = request.form.get('category')
        price = float(request.form.get('price'))
        manufacturer = request.form.get('manufacturer')
        expiry_date_str = request.form.get('expiry_date', '').strip()
        stock_quantity_str = request.form.get('stock_quantity', '').strip()

        medicine = Medicine(
            name=name, category=category,
            price=price, manufacturer=manufacturer,
            created_by=current_user.id
        )
        db.session.add(medicine)
        db.session.commit()

        # 如果填写了批次信息，同时入库第一批
        if expiry_date_str and stock_quantity_str:
            batch = Batch(
                medicine_id=medicine.id,
                expiry_date=datetime.strptime(expiry_date_str, '%Y-%m-%d').date(),
                stock_quantity=int(stock_quantity_str),
                created_by=current_user.id
            )
            db.session.add(batch)
            db.session.commit()
            log_history('入库', 'batch', batch.id, {
                'name': name, 'batch_id': batch.id,
                'stock_quantity': batch.stock_quantity,
                'expiry_date': expiry_date_str
            })

        log_history('添加', 'medicine', medicine.id, {
            'name': name, 'category': category,
            'price': price, 'manufacturer': manufacturer
        })

        flash('药品种类添加成功!', 'success')
        return redirect(url_for('index'))

    return render_template('add_medicine.html', categories=categories)


@app.route('/edit_medicine/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_medicine(id):
    """编辑药品种类信息（不含批次）"""
    medicine = Medicine.query.get_or_404(id)
    categories = Category.query.all()

    if request.method == 'POST':
        original_values = {
            'name': medicine.name, 'category': medicine.category,
            'price': medicine.price, 'manufacturer': medicine.manufacturer
        }

        medicine.name = request.form.get('name')
        medicine.category = request.form.get('category')
        medicine.price = float(request.form.get('price'))
        medicine.manufacturer = request.form.get('manufacturer')

        db.session.commit()

        log_history('更新', 'medicine', medicine.id, {
            'original': original_values,
            'new': {
                'name': medicine.name, 'category': medicine.category,
                'price': medicine.price, 'manufacturer': medicine.manufacturer
            }
        })

        flash('药品种类信息更新成功!', 'success')
        return redirect(url_for('index'))

    return render_template('edit_medicine.html', medicine=medicine, categories=categories)


@app.route('/delete_medicine/<int:id>')
@login_required
def delete_medicine(id):
    """删除药品种类（必须先删除所有批次）"""
    if not current_user.is_admin:
        flash('仅管理员可删除', 'danger')
        return redirect(url_for('index'))

    medicine = Medicine.query.get_or_404(id)

    # 检查是否有未删除的批次
    if medicine.batches:
        flash(f'无法删除，该药品种类下还有 {len(medicine.batches)} 个批次，请先删除所有批次！', 'danger')
        return redirect(url_for('index'))

    log_history('删除', 'medicine', medicine.id, {
        'name': medicine.name, 'category': medicine.category,
        'price': medicine.price, 'manufacturer': medicine.manufacturer
    })

    db.session.delete(medicine)
    db.session.commit()
    flash('药品种类删除成功!', 'success')
    return redirect(url_for('index'))


# ─── 批次管理 ──────────────────────────────────

@app.route('/add_batch/<int:medicine_id>', methods=['GET', 'POST'])
@login_required
def add_batch(medicine_id):
    """为指定药品添加新批次（入库）"""
    medicine = Medicine.query.get_or_404(medicine_id)

    if request.method == 'POST':
        expiry_date = datetime.strptime(request.form.get('expiry_date'), '%Y-%m-%d').date()
        stock_quantity = int(request.form.get('stock_quantity'))

        batch = Batch(
            medicine_id=medicine_id,
            expiry_date=expiry_date,
            stock_quantity=stock_quantity,
            created_by=current_user.id
        )
        db.session.add(batch)
        db.session.commit()

        log_history('入库', 'batch', batch.id, {
            'name': medicine.name,
            'batch_id': batch.id,
            'stock_quantity': stock_quantity,
            'expiry_date': expiry_date.strftime('%Y-%m-%d')
        })

        flash(f'{medicine.name} 入库成功！', 'success')
        return redirect(url_for('index'))

    return render_template('add_batch.html', medicine=medicine)


@app.route('/edit_batch/<int:id>', methods=['GET', 'POST'])
@login_required
def edit_batch(id):
    """编辑批次信息"""
    batch = Batch.query.get_or_404(id)
    medicine = batch.medicine

    if request.method == 'POST':
        original_values = {
            'stock_quantity': batch.stock_quantity,
            'expiry_date': batch.expiry_date.strftime('%Y-%m-%d')
        }

        batch.stock_quantity = int(request.form.get('stock_quantity'))
        batch.expiry_date = datetime.strptime(request.form.get('expiry_date'), '%Y-%m-%d').date()

        db.session.commit()

        log_history('更新', 'batch', batch.id, {
            'original': original_values,
            'new': {
                'stock_quantity': batch.stock_quantity,
                'expiry_date': batch.expiry_date.strftime('%Y-%m-%d')
            }
        })

        flash('批次信息更新成功!', 'success')
        return redirect(url_for('index'))

    return render_template('edit_batch.html', batch=batch, medicine=medicine)


@app.route('/delete_batch/<int:id>')
@login_required
def delete_batch(id):
    """删除批次"""
    if not current_user.is_admin:
        flash('仅管理员可删除', 'danger')
        return redirect(url_for('index'))

    batch = Batch.query.get_or_404(id)
    medicine_name = batch.medicine.name

    log_history('删除', 'batch', batch.id, {
        'name': medicine_name,
        'batch_id': batch.id,
        'stock_quantity': batch.stock_quantity,
        'expiry_date': batch.expiry_date.strftime('%Y-%m-%d')
    })

    db.session.delete(batch)
    db.session.commit()
    flash(f'批次删除成功！', 'success')
    return redirect(url_for('index'))


# ─── 搜索 ──────────────────────────────────

@app.route('/search_medicine', methods=['GET', 'POST'])
@login_required
def search_medicine():
    batches = []
    now = datetime.now().date()
    thirty_days = now + timedelta(days=30)
    seven_days = now + timedelta(days=7)
    three_months = now + timedelta(days=90)

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        category = request.form.get('category', '').strip()
        min_stock = request.form.get('min_stock', '').strip()
        max_stock = request.form.get('max_stock', '').strip()
        min_expiry = request.form.get('min_expiry', '').strip()
        max_expiry = request.form.get('max_expiry', '').strip()

        query = Batch.query.join(Medicine)

        if name:
            query = query.filter(Medicine.name.ilike(f'%{name}%'))
        if category:
            query = query.filter(Medicine.category == category)
        if min_stock:
            query = query.filter(Batch.stock_quantity >= int(min_stock))
        if max_stock:
            query = query.filter(Batch.stock_quantity <= int(max_stock))
        if min_expiry:
            query = query.filter(Batch.expiry_date >= datetime.strptime(min_expiry, '%Y-%m-%d').date())
        if max_expiry:
            query = query.filter(Batch.expiry_date <= datetime.strptime(max_expiry, '%Y-%m-%d').date())

        batches = query.order_by(Batch.expiry_date.asc()).all()

    all_categories = Category.query.all()
    return render_template('search_medicine.html', batches=batches,
                           all_categories=all_categories,
                           now=now, thirty_days=thirty_days,
                           seven_days=seven_days, three_months=three_months)


# ─── 历史记录 ──────────────────────────────────

@app.route('/history')
@login_required
def history():
    logs = HistoryLog.query.order_by(HistoryLog.created_at.desc()).all()
    return render_template('history.html', logs=logs)


@app.route('/delete_log/<int:id>')
@login_required
def delete_log(id):
    log = HistoryLog.query.get_or_404(id)
    db.session.delete(log)
    db.session.commit()
    flash('操作记录已删除', 'success')
    return redirect(url_for('history'))


# ─── 分类管理 ──────────────────────────────────

@app.route('/category', methods=['GET', 'POST'])
@login_required
def category():
    if request.method == 'POST':
        new_cat = request.form.get('new_category', '').strip()
        if new_cat:
            existing = Category.query.filter_by(name=new_cat).first()
            if existing:
                flash(f'分类 "{new_cat}" 已存在', 'info')
            else:
                cat = Category(name=new_cat)
                db.session.add(cat)
                db.session.commit()
                flash(f'分类 "{new_cat}" 添加成功!', 'success')
        return redirect(url_for('category'))

    all_cats = Category.query.all()
    categories = []
    for c in all_cats:
        count = db.session.query(Medicine).filter_by(category=c.name).count()
        categories.append({'id': c.id, 'name': c.name, 'medicine_count': count})

    return render_template('category.html', categories=categories)


@app.route('/delete_category/<int:id>')
@login_required
def delete_category(id):
    if not current_user.is_admin:
        flash('需要管理员权限', 'danger')
        return redirect(url_for('category'))

    cat = Category.query.get_or_404(id)
    # 检查是否有药品使用该分类
    used = Medicine.query.filter_by(category=cat.name).count()
    if used > 0:
        flash(f'分类 "{cat.name}" 下有 {used} 个药品，无法删除', 'danger')
    else:
        db.session.delete(cat)
        db.session.commit()
        flash(f'分类 "{cat.name}" 已删除', 'success')
    return redirect(url_for('category'))


# ─── 数据导出 ──────────────────────────────────

@app.route('/export')
@login_required
def export_medicines():
    batches = Batch.query.order_by(Batch.medicine_id, Batch.expiry_date).all()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '药品批次列表'

    header = ['批次ID', '药品名称', '分类', '单价', '批次库存', '过期日期', '生产商']
    header_fill = PatternFill(start_color='4361EE', end_color='4361EE', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True)

    for col, h in enumerate(header, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center')

    thin = Side(style='thin', color='DDDDDD')
    for i, b in enumerate(batches, 2):
        m = b.medicine
        ws.cell(row=i, column=1, value=b.id)
        ws.cell(row=i, column=2, value=m.name)
        ws.cell(row=i, column=3, value=m.category)
        ws.cell(row=i, column=4, value=m.price)
        ws.cell(row=i, column=5, value=b.stock_quantity)
        ws.cell(row=i, column=6, value=b.expiry_date.strftime('%Y-%m-%d'))
        ws.cell(row=i, column=7, value=m.manufacturer)
        for col in range(1, 8):
            ws.cell(row=i, column=col).border = Border(bottom=thin, right=thin)

    for col in range(1, 8):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 18

    ws.column_dimensions['B'].width = 20
    ws.column_dimensions['G'].width = 22

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    flash('导出成功!', 'success')
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'medicine_export_{datetime.now().strftime("%Y%m%d")}.xlsx'
    )


# ─── 批量导入 ──────────────────────────────────

@app.route('/import', methods=['GET', 'POST'])
@login_required
def import_medicines():
    if request.method == 'POST':
        file = request.files.get('file')
        if not file:
            flash('请选择文件', 'danger')
            return redirect(url_for('import_medicines'))

        try:
            wb = openpyxl.load_workbook(file)
            ws = wb.active

            imported = 0
            errors = []

            for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
                if not row[0]:
                    continue
                try:
                    name = row[1] if len(row) > 1 else None
                    category = row[2] if len(row) > 2 else '其他'
                    stock = int(row[3]) if len(row) > 3 and row[3] else 0
                    price = float(row[4]) if len(row) > 4 and row[4] else 0.0
                    expiry = row[5] if len(row) > 5 else None
                    manufacturer = row[6] if len(row) > 6 else '未知'

                    if not name or not expiry:
                        errors.append(f'第{row_idx}行：名称或日期为空')
                        continue

                    expiry_date = expiry
                    if isinstance(expiry, str):
                        expiry_date = datetime.strptime(expiry, '%Y-%m-%d').date()

                    med = Medicine(
                        name=name, category=category, stock_quantity=stock,
                        price=price, expiry_date=expiry_date,
                        manufacturer=manufacturer, created_by=current_user.id
                    )
                    db.session.add(med)
                    db.session.commit()
                    imported += 1
                except Exception as e:
                    errors.append(f'第{row_idx}行：{str(e)}')

            if imported > 0:
                flash(f'成功导入 {imported} 条药品记录', 'success')
            for err in errors:
                flash(err, 'warning')

            return redirect(url_for('index'))

        except Exception as e:
            flash(f'文件读取失败：{str(e)}', 'danger')

    return render_template('import.html')


# ─── API ───────────────────────────────────────

@app.route('/api/medicines')
@login_required
def api_medicines():
    medicines = Medicine.query.all()
    return jsonify([{
        'id': m.id, 'name': m.name, 'category': m.category,
        'stock_quantity': m.stock_quantity, 'price': m.price,
        'expiry_date': m.expiry_date.strftime('%Y-%m-%d'),
        'manufacturer': m.manufacturer,
        'created_at': m.created_at.strftime('%Y-%m-%d %H:%M:%S')
    } for m in medicines])


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)

import os
import json
import re
import time
from flask import Flask, request, redirect, jsonify, send_from_directory, session
import mysql.connector
from mysql.connector import errors
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder='.', static_url_path='')
app.secret_key = 'foodopia_secret_key_2024'
app.config['SESSION_COOKIE_SECURE'] = False  # Allow HTTP in development
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400 * 7  # 7 days

DB_HOST = 'localhost'
DB_USER = 'root'
DB_PASSWORD = ''
DB_NAME = 'foodopia'


def get_db_connection():
    return mysql.connector.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        auth_plugin='mysql_native_password'
    )


def initialize_database():
    cnx = mysql.connector.connect(host=DB_HOST, user=DB_USER, password=DB_PASSWORD)
    cursor = cnx.cursor()
    cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    cnx.database = DB_NAME
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY,
            full_name VARCHAR(120) NOT NULL,
            email VARCHAR(180) NOT NULL UNIQUE,
            password VARCHAR(255) NOT NULL,
            phone VARCHAR(30) DEFAULT '',
            address TEXT DEFAULT '',
            active TINYINT(1) DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS admins (
            id INT AUTO_INCREMENT PRIMARY KEY,
            username VARCHAR(80) NOT NULL UNIQUE,
            password VARCHAR(255) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_email VARCHAR(180),
            order_number VARCHAR(50) NOT NULL UNIQUE,
            customer_name VARCHAR(120) NOT NULL,
            phone VARCHAR(20) NOT NULL,
            address TEXT NOT NULL,
            payment_method VARCHAR(20) NOT NULL,
            subtotal DECIMAL(10,2) NOT NULL,
            delivery DECIMAL(10,2) NOT NULL,
            total DECIMAL(10,2) NOT NULL,
            cart_json TEXT NOT NULL,
            payment_status VARCHAR(50) DEFAULT 'pending',
            order_status VARCHAR(50) DEFAULT 'received',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS user_carts (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_email VARCHAR(180) NOT NULL,
            cart_json TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY unique_user_email (user_email),
            FOREIGN KEY (user_email) REFERENCES users(email) ON DELETE CASCADE
        ) ENGINE=InnoDB
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS feedback (
            id INT AUTO_INCREMENT PRIMARY KEY,
            order_number VARCHAR(50),
            customer_name VARCHAR(100),
            customer_email VARCHAR(180),
            rating INT,
            feedback_text TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
        """
    )
    # Add missing columns if they don't exist
    cursor.execute("ALTER TABLE feedback ADD COLUMN IF NOT EXISTS customer_name VARCHAR(100)")
    cursor.execute("ALTER TABLE feedback ADD COLUMN IF NOT EXISTS customer_email VARCHAR(180)")
    
    # Add missing columns to orders table if they don't exist
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS user_email VARCHAR(180)")
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS order_number VARCHAR(50)")
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_option VARCHAR(50) DEFAULT 'restaurant'")
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS order_source VARCHAR(50) DEFAULT 'restaurant'")
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_status VARCHAR(50) DEFAULT 'pending'")
    cursor.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS order_status VARCHAR(50) DEFAULT 'received'")
    
    admin_password = generate_password_hash('Admin@123')
    cursor.execute("DELETE FROM admins WHERE username = %s", ('admin',))
    cursor.execute(
        "INSERT INTO admins (username, password) VALUES (%s, %s) ON DUPLICATE KEY UPDATE password = VALUES(password)",
        ('admin@gmail.com', admin_password)
    )
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name VARCHAR(120) DEFAULT ''")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(30) DEFAULT ''")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS active TINYINT(1) DEFAULT 1")
    cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS address TEXT DEFAULT ''")
    # No legacy users.name column exists in the current schema, skip migrate from it
    # Add default test user
    test_password = generate_password_hash('test123')
    cursor.execute("DELETE FROM users WHERE email = %s", ('test@test.com',))
    cursor.execute(
        "INSERT INTO users (full_name, email, password, phone, address, active) VALUES (%s, %s, %s, %s, %s, 1)",
        ('Test User', 'test@test.com', test_password, '1234567890', '123 Test Street, Test City, Test State')
    )
    
    # Add admin user for admin.html access
    admin_user_password = generate_password_hash('Admin@123')
    cursor.execute("DELETE FROM users WHERE email = %s", ('admin@gmail.com',))
    cursor.execute(
        "INSERT INTO users (full_name, email, password, phone, address, active) VALUES (%s, %s, %s, %s, %s, 1)",
        ('Admin User', 'admin@gmail.com', admin_user_password, '9876543210', 'Admin Office, Legacy Spicy')
    )
    cursor.close()
    cnx.close()

def query_one(query, params):
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute(query, params)
    result = cursor.fetchone()
    cursor.close()
    cnx.close()
    return result


def run_modification(query, params):
    cnx = get_db_connection()
    cursor = cnx.cursor()
    cursor.execute(query, params)
    cnx.commit()
    last_id = cursor.lastrowid
    cursor.close()
    cnx.close()
    return last_id


@app.route('/api/status')
def status():
    return jsonify(message='Backend running', status='ok')


@app.route('/api/register', methods=['POST'])
def register():
    data = request.get_json(silent=True) or request.form
    full_name = data.get('full_name', '').strip()
    email = data.get('email', '').strip().lower()
    phone = data.get('phone', '').strip()
    password = data.get('password', '')
    confirm_password = data.get('confirm_password', '')

    # Server-side validations
    if not full_name or not email or not phone or not password or not confirm_password:
        return jsonify(error='All fields are required'), 400

    if len(full_name) <= 2:
        return jsonify(error='Name must be more than 2 characters'), 400

    if not re.match(r'^\d{10}$', phone):
        return jsonify(error='Phone number must be exactly 10 digits'), 400

    if len(password) < 8 or not re.search(r'[A-Z]', password) or not re.search(r'[a-z]', password) or not re.search(r'[!@#$%^&*()_+\-=\[\]{};\':"\\|,.<>\/?]', password):
        return jsonify(error='Password must be at least 8 characters with 1 uppercase, 1 lowercase, and 1 special character'), 400

    if password != confirm_password:
        return jsonify(error='Passwords do not match'), 400

    if not re.match(r'^.{3,}@gmail\.com$', email):
        return jsonify(error='Email must have more than 3 characters with @gmail.com'), 400

    hashed_password = generate_password_hash(password)

    try:
        run_modification(
            'INSERT INTO users (full_name, email, password, phone) VALUES (%s, %s, %s, %s)',
            (full_name, email, hashed_password, phone)
        )
    except mysql.connector.IntegrityError:
        return jsonify(error='Email already registered'), 400

    return jsonify(success=True)


@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json(silent=True) or request.form
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')

    if not email or not password:
        return jsonify(error='Email and password are required'), 400

    user = query_one('SELECT * FROM users WHERE email = %s AND active = 1', (email,))
    if not user or not check_password_hash(user['password'], password):
        return jsonify(error='Invalid credentials'), 401

    # Set session variables
    session.permanent = True
    session['user_email'] = email
    session['user_id'] = user['id']
    session['user_name'] = user.get('full_name', user.get('name', ''))

    if request.is_json:
        return jsonify(success=True, user_email=email)
    return redirect('/index.html')


@app.route('/api/user', methods=['GET'])
def get_user():
    user_email = session.get('user_email')
    if not user_email:
        return jsonify(logged_in=False), 401
    
    return jsonify(logged_in=True, user_email=user_email)


@app.route('/api/users', methods=['POST'])
def create_user():
    data = request.get_json(silent=True) or request.form
    name = data.get('full_name', '').strip()
    email = data.get('email', '').strip().lower()
    phone = data.get('phone', '').strip()
    password = data.get('password', '')

    if not name or not email or not password:
        return jsonify(error='Name, email and password are required'), 400

    hashed_password = generate_password_hash(password)

    try:
        run_modification(
            'INSERT INTO users (full_name, email, password, phone) VALUES (%s, %s, %s, %s)',
            (name, email, hashed_password, phone)
        )
    except mysql.connector.IntegrityError:
        return jsonify(error='Email already registered'), 400

    user = query_one('SELECT id, full_name, email, phone, active, created_at FROM users WHERE email = %s', (email,))
    user['full_name'] = user.get('full_name', '')
    user['active'] = bool(user['active'])
    return jsonify(user), 201


@app.route('/api/users', methods=['GET'])
def list_users():
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute('SELECT id, full_name, email, phone, active, created_at FROM users ORDER BY id ASC')
    users = cursor.fetchall()
    cursor.close()
    cnx.close()

    for user in users:
        user['full_name'] = user.get('full_name', '')
        user['active'] = bool(user['active'])
        user.setdefault('phone', '')

    return jsonify(users)


@app.route('/api/users/<int:user_id>', methods=['GET'])
def get_user_by_id(user_id):
    user = query_one('SELECT id, full_name, email, phone, active, created_at FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404
    user['full_name'] = user.get('full_name', '')
    user['active'] = bool(user['active'])
    user.setdefault('phone', '')
    return jsonify(user)


@app.route('/api/users/<int:user_id>', methods=['PUT'])
def update_user(user_id):
    data = request.get_json(silent=True) or request.form
    name = data.get('full_name', '').strip()
    email = data.get('email', '').strip().lower()
    phone = data.get('phone', '').strip()
    address = data.get('address', '').strip()
    active = data.get('active')
    password = data.get('password', '')

    if not name or not email:
        return jsonify(error='Name and email are required'), 400

    existing = query_one('SELECT id FROM users WHERE email = %s AND id != %s', (email, user_id))
    if existing:
        return jsonify(error='Email already taken'), 400

    updates = ['full_name = %s', 'email = %s', 'phone = %s', 'address = %s']
    params = [name, email, phone, address]
    if active is not None:
        updates.append('active = %s')
        params.append(1 if str(active).lower() in ['1', 'true', 'yes'] else 0)
    if password:
        updates.append('password = %s')
        params.append(generate_password_hash(password))
    params.append(user_id)

    run_modification(f"UPDATE users SET {', '.join(updates)} WHERE id = %s", tuple(params))
    return jsonify(success=True)


@app.route('/api/users/<int:user_id>', methods=['DELETE'])
def delete_user(user_id):
    user = query_one('SELECT id FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404

    run_modification('DELETE FROM users WHERE id = %s', (user_id,))
    return jsonify(success=True)


@app.route('/api/reset_password', methods=['POST'])
def reset_password():
    data = request.get_json()
    email = data.get('email', '').strip().lower()
    new_password = data.get('new_password', '')

    if not email or not new_password:
        return jsonify(error='Email and new password are required'), 400

    # Check if user exists
    user = query_one('SELECT id FROM users WHERE email = %s', (email,))
    if not user:
        return jsonify(error='User not found'), 404

    # Validate password
    if len(new_password) < 8 or not re.search(r'[A-Z]', new_password) or not re.search(r'[a-z]', new_password) or not re.search(r'[!@#$%^&*()_+\-=\[\]{};\':"\\|,.<>\/?]', new_password):
        return jsonify(error='Password must be at least 8 characters with 1 uppercase, 1 lowercase, and 1 special character'), 400

    hashed_password = generate_password_hash(new_password)
    run_modification('UPDATE users SET password = %s WHERE email = %s', (hashed_password, email))

    return jsonify(success=True)


@app.route('/api/admin_login', methods=['POST'])
def admin_login():
    data = request.get_json(silent=True) or request.form
    admin_email = data.get('admin_email', '').strip().lower()
    password = data.get('admin_password', '')

    if not admin_email or not password:
        return jsonify(error='Admin email and password are required'), 400

    admin = query_one('SELECT * FROM admins WHERE username = %s', (admin_email,))
    if not admin or not check_password_hash(admin['password'], password):
        return jsonify(error='Invalid admin credentials'), 401

    # Set admin session
    session['admin_username'] = admin['username']
    session['is_admin'] = True

    if request.is_json:
        return jsonify(success=True)
    return redirect('/admin.html')


@app.route('/api/admin/users', methods=['GET'])
def get_admin_users():
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    
    # Get users with order statistics
    cursor.execute('''
        SELECT 
            u.id, u.full_name, u.email, u.phone, u.address, u.created_at,
            COUNT(o.id) as orders_count,
            COALESCE(SUM(CASE WHEN o.payment_status = 'paid' THEN o.total ELSE 0 END), 0) as total_spent
        FROM users u
        LEFT JOIN orders o ON u.email = o.user_email
        GROUP BY u.id, u.full_name, u.email, u.phone, u.address, u.created_at
        ORDER BY u.created_at DESC
    ''')
    
    users = cursor.fetchall()
    cursor.close()
    cnx.close()
    
    return jsonify(users=users)


@app.route('/api/admin/orders', methods=['GET'])
def get_admin_orders():
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute('SELECT * FROM orders ORDER BY created_at DESC')
    orders = cursor.fetchall()
    cursor.close()
    cnx.close()
    
    # Parse cart_json for each order
    for order in orders:
        try:
            order['items'] = json.loads(order['cart_json']) if order['cart_json'] else []
        except:
            order['items'] = []
        del order['cart_json']
    
    return jsonify(orders=orders)


@app.route('/api/admin/orders/<int:order_id>', methods=['GET'])
def get_admin_order(order_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute('SELECT * FROM orders WHERE id = %s', (order_id,))
    order = cursor.fetchone()
    cursor.close()
    cnx.close()
    
    if not order:
        return jsonify(error='Order not found'), 404
    
    # Parse cart_json for display
    try:
        order['items'] = json.loads(order['cart_json']) if order['cart_json'] else []
    except:
        order['items'] = []
    
    return jsonify(order)


@app.route('/api/admin/orders/<int:order_id>', methods=['PUT'])
def update_admin_order(order_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    data = request.get_json()
    payment_status = data.get('payment_status')
    order_status = data.get('order_status')
    subtotal = data.get('subtotal')
    delivery = data.get('delivery')
    total = data.get('total')
    
    # Check if there's something to update
    if not any([payment_status, order_status, subtotal is not None, delivery is not None, total is not None]):
        return jsonify(error='Nothing to update'), 400
    
    # Update order fields
    if subtotal is not None:
        run_modification('UPDATE orders SET subtotal = %s WHERE id = %s', (float(subtotal), order_id))
    
    if delivery is not None:
        run_modification('UPDATE orders SET delivery = %s WHERE id = %s', (float(delivery), order_id))
    
    if total is not None:
        run_modification('UPDATE orders SET total = %s WHERE id = %s', (float(total), order_id))
    
    if payment_status:
        run_modification('UPDATE orders SET payment_status = %s WHERE id = %s', (payment_status, order_id))
    
    if order_status:
        run_modification('UPDATE orders SET order_status = %s WHERE id = %s', (order_status, order_id))
    
    return jsonify(success=True, message='Order updated successfully')


@app.route('/api/admin/orders/<int:order_id>', methods=['DELETE'])
def delete_admin_order(order_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403

    order = query_one('SELECT id FROM orders WHERE id = %s', (order_id,))
    if not order:
        return jsonify(error='Order not found'), 404

    run_modification('DELETE FROM orders WHERE id = %s', (order_id,))
    return jsonify(success=True, message='Order deleted successfully')


@app.route('/api/admin/users/<int:user_id>', methods=['DELETE'])
def delete_admin_user(user_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    # Check if user exists
    user = query_one('SELECT email FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404
    
    # Delete user's orders, cart, and user record
    run_modification('DELETE FROM orders WHERE user_email = %s', (user['email'],))
    run_modification('DELETE FROM user_carts WHERE user_email = %s', (user['email'],))
    run_modification('DELETE FROM users WHERE id = %s', (user_id,))
    
    return jsonify(success=True, message='User deleted successfully')

@app.route('/api/admin/orders/<int:order_id>/items', methods=['POST'])
def add_order_item(order_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403

    data = request.get_json()
    product_name = data.get('product_name')
    price = data.get('price')
    product_image = data.get('product_image')
    quantity = data.get('quantity', 1)

    if not product_name or not price:
        return jsonify(error='Product name and price are required'), 400

    # Get current order
    order = query_one('SELECT cart_json FROM orders WHERE id = %s', (order_id,))
    if not order:
        return jsonify(error='Order not found'), 404

    # Parse existing items
    try:
        items = json.loads(order['cart_json'] or '[]')
    except:
        items = []

    # Add new item
    items.append({
        'product_name': product_name,
        'price': float(price),
        'product_image': product_image,
        'quantity': int(quantity)
    })

    # Update order with new items
    run_modification(
        'UPDATE orders SET cart_json = %s WHERE id = %s',
        (json.dumps(items), order_id)
    )

    # Return updated order
    updated_order = query_one('SELECT * FROM orders WHERE id = %s', (order_id,))
    try:
        updated_order['items'] = json.loads(updated_order['cart_json'] or '[]')
    except:
        updated_order['items'] = []

    return jsonify(success=True, message='Item added', order=updated_order)


@app.route('/api/admin/orders/<int:order_id>/items/<int:item_index>', methods=['PUT'])
def update_order_item(order_id, item_index):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403

    data = request.get_json()
    quantity = data.get('quantity')

    if quantity is None or int(quantity) < 1:
        return jsonify(error='Quantity must be at least 1'), 400

    # Get current order
    order = query_one('SELECT cart_json FROM orders WHERE id = %s', (order_id,))
    if not order:
        return jsonify(error='Order not found'), 404

    # Parse existing items
    try:
        items = json.loads(order['cart_json'] or '[]')
    except:
        items = []

    if item_index < 0 or item_index >= len(items):
        return jsonify(error='Item not found'), 404

    # Update item quantity
    items[item_index]['quantity'] = int(quantity)

    # Update order with modified items
    run_modification(
        'UPDATE orders SET cart_json = %s WHERE id = %s',
        (json.dumps(items), order_id)
    )

    # Return updated order
    updated_order = query_one('SELECT * FROM orders WHERE id = %s', (order_id,))
    try:
        updated_order['items'] = json.loads(updated_order['cart_json'] or '[]')
    except:
        updated_order['items'] = []

    return jsonify(success=True, message='Item quantity updated', order=updated_order)


@app.route('/api/admin/orders/<int:order_id>/items/<int:item_index>', methods=['DELETE'])
def delete_order_item(order_id, item_index):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403

    # Get current order
    order = query_one('SELECT cart_json FROM orders WHERE id = %s', (order_id,))
    if not order:
        return jsonify(error='Order not found'), 404

    # Parse existing items
    try:
        items = json.loads(order['cart_json'] or '[]')
    except:
        items = []

    if item_index < 0 or item_index >= len(items):
        return jsonify(error='Item not found'), 404

    # Remove item
    items.pop(item_index)

    # Update order with modified items
    run_modification(
        'UPDATE orders SET cart_json = %s WHERE id = %s',
        (json.dumps(items), order_id)
    )

    # Return updated order
    updated_order = query_one('SELECT * FROM orders WHERE id = %s', (order_id,))
    try:
        updated_order['items'] = json.loads(updated_order['cart_json'] or '[]')
    except:
        updated_order['items'] = []

    return jsonify(success=True, message='Item removed', order=updated_order)

@app.route('/api/admin/users/<int:user_id>', methods=['PUT'])
def update_admin_user(user_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    data = request.get_json()
    full_name = data.get('full_name', '').strip()
    phone = data.get('phone', '').strip()
    password = data.get('password', '').strip()
    
    if not full_name or not phone:
        return jsonify(error='Full name and phone are required'), 400
    
    # Update user with or without password
    if password:
        hashed_password = generate_password_hash(password)
        run_modification('UPDATE users SET full_name = %s, phone = %s, password = %s WHERE id = %s', (full_name, phone, hashed_password, user_id))
    else:
        run_modification('UPDATE users SET full_name = %s, phone = %s WHERE id = %s', (full_name, phone, user_id))
    
    return jsonify(success=True, message='User updated successfully')


@app.route('/api/admin/users/<int:user_id>/details', methods=['GET'])
def get_admin_user_details(user_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    user = query_one('SELECT * FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404
    
    return jsonify(user)


@app.route('/api/admin/users/<int:user_id>/cart', methods=['GET', 'POST', 'DELETE'])
def manage_admin_user_cart(user_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    # Get user email
    user = query_one('SELECT email FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404
    
    user_email = user['email']
    
    if request.method == 'GET':
        cart = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
        if not cart:
            return jsonify(items=[], count=0)
        
        try:
            items = json.loads(cart['cart_json'])
            count = sum(item.get('quantity', 1) for item in items)
            return jsonify(items=items, count=count)
        except:
            return jsonify(items=[], count=0)
    
    elif request.method == 'POST':
        data = request.get_json()
        product_name = data.get('product_name')
        price = data.get('price')
        quantity = data.get('quantity', 1)
        
        if not product_name or not price:
            return jsonify(error='Product name and price required'), 400
        
        # Get current cart
        cart = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
        items = []
        if cart and cart['cart_json']:
            try:
                items = json.loads(cart['cart_json'])
            except:
                items = []
        
        # Add item
        items.append({
            'product_name': product_name,
            'price': float(price),
            'quantity': int(quantity)
        })
        
        # Save cart
        cart_json = json.dumps(items)
        run_modification(
            'INSERT INTO user_carts (user_email, cart_json) VALUES (%s, %s) ON DUPLICATE KEY UPDATE cart_json = VALUES(cart_json)',
            (user_email, cart_json)
        )
        
        return jsonify(success=True, message='Item added to cart')
    
    elif request.method == 'DELETE':
        run_modification('DELETE FROM user_carts WHERE user_email = %s', (user_email,))
        return jsonify(success=True, message='Cart cleared')


@app.route('/api/admin/users/<int:user_id>/cart/<int:item_id>', methods=['PUT', 'DELETE'])
def manage_admin_user_cart_item(user_id, item_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    # Get user email
    user = query_one('SELECT email FROM users WHERE id = %s', (user_id,))
    if not user:
        return jsonify(error='User not found'), 404
    
    user_email = user['email']
    
    # Get current cart
    cart = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
    if not cart or not cart['cart_json']:
        return jsonify(error='Cart not found'), 404
    
    try:
        items = json.loads(cart['cart_json'])
    except:
        return jsonify(error='Invalid cart data'), 500
    
    if item_id < 0 or item_id >= len(items):
        return jsonify(error='Item not found'), 404
    
    if request.method == 'PUT':
        data = request.get_json()
        quantity = data.get('quantity')
        if quantity is not None:
            items[item_id]['quantity'] = int(quantity)
            
            # Save updated cart
            cart_json = json.dumps(items)
            run_modification('UPDATE user_carts SET cart_json = %s WHERE user_email = %s', (cart_json, user_email))
            
            return jsonify(success=True, message='Item updated')
    
    elif request.method == 'DELETE':
        items.pop(item_id)
        
        # Save updated cart
        cart_json = json.dumps(items)
        run_modification('UPDATE user_carts SET cart_json = %s WHERE user_email = %s', (cart_json, user_email))
        
        return jsonify(success=True, message='Item removed')


@app.route('/api/admin/users/<int:user_id>/messages', methods=['GET', 'POST'])
def manage_admin_user_messages(user_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    # For now, return empty messages array since there's no messages table
    if request.method == 'GET':
        return jsonify([])
    
    elif request.method == 'POST':
        # Could implement message sending later
        return jsonify(success=True, message='Message sent')


@app.route('/api/admin/feedback', methods=['GET'])
def get_admin_feedback():
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute('SELECT * FROM feedback ORDER BY created_at DESC')
    feedback = cursor.fetchall()
    cursor.close()
    cnx.close()
    
    return jsonify(feedback=feedback)


@app.route('/api/cart', methods=['GET', 'POST'])
def manage_cart():
    # Get user email from session
    user_email = session.get('user_email')
    
    if request.method == 'GET':
        if not user_email:
            return jsonify(error='Not logged in'), 401
        
        cart = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
        if not cart:
            return jsonify(items=[], count=0)
        
        try:
            items = json.loads(cart['cart_json'])
            count = sum(item.get('quantity', 1) for item in items)
            return jsonify(items=items, count=count)
        except:
            return jsonify(items=[], count=0)
    
    elif request.method == 'POST':
        if not user_email:
            return jsonify(error='Not logged in'), 401
        
        data = request.get_json()
        product_name = data.get('product_name', '').strip()
        product_image = data.get('product_image', '').strip()
        price = float(data.get('price', 0))
        quantity = int(data.get('quantity', 1))
        
        if not product_name or price <= 0:
            return jsonify(error='Invalid product data'), 400
        
        # Get existing cart
        cart_row = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
        if cart_row:
            try:
                items = json.loads(cart_row['cart_json'])
            except:
                items = []
        else:
            items = []
        
        # Check if item already exists
        existing = next((item for item in items if item['product_name'] == product_name), None)
        if existing:
            existing['quantity'] = existing.get('quantity', 1) + quantity
        else:
            items.append({
                'id': len(items) + 1,
                'product_name': product_name,
                'product_image': product_image,
                'price': price,
                'quantity': quantity
            })
        
        # Save cart
        cart_json = json.dumps(items)
        if cart_row:
            run_modification('UPDATE user_carts SET cart_json = %s WHERE user_email = %s', (cart_json, user_email))
        else:
            run_modification('INSERT INTO user_carts (user_email, cart_json) VALUES (%s, %s)', (user_email, cart_json))
        
        count = sum(item.get('quantity', 1) for item in items)
        return jsonify(success=True, count=count)


@app.route('/api/cart/<int:item_id>', methods=['PUT', 'DELETE'])
def update_cart_item(item_id):
    user_email = session.get('user_email')
    
    if not user_email:
        return jsonify(error='Not logged in'), 401
    
    cart_row = query_one('SELECT cart_json FROM user_carts WHERE user_email = %s', (user_email,))
    if not cart_row:
        return jsonify(error='Cart not found'), 404
    
    try:
        items = json.loads(cart_row['cart_json'])
    except:
        return jsonify(error='Invalid cart data'), 400
    
    if request.method == 'PUT':
        data = request.get_json()
        quantity = int(data.get('quantity', 1))
        
        item = next((item for item in items if item['id'] == item_id), None)
        if not item:
            return jsonify(error='Item not found'), 404
        
        if quantity < 1:
            items = [i for i in items if i['id'] != item_id]
        else:
            item['quantity'] = quantity
        
        cart_json = json.dumps(items)
        run_modification('UPDATE user_carts SET cart_json = %s WHERE user_email = %s', (cart_json, user_email))
        count = sum(i.get('quantity', 1) for i in items)
        return jsonify(success=True, count=count)
    
    elif request.method == 'DELETE':
        items = [i for i in items if i['id'] != item_id]
        cart_json = json.dumps(items)
        run_modification('UPDATE user_carts SET cart_json = %s WHERE user_email = %s', (cart_json, user_email))
        count = sum(i.get('quantity', 1) for i in items)
        return jsonify(success=True, count=count)


@app.route('/api/cart', methods=['DELETE'])
def clear_cart():
    user_email = session.get('user_email')
    
    if not user_email:
        return jsonify(error='Not logged in'), 401
    
    # Delete the entire cart for this user
    run_modification('DELETE FROM user_carts WHERE user_email = %s', (user_email,))
    
    return jsonify(success=True, message='Cart cleared successfully')


@app.route('/api/order', methods=['POST'])
def create_order():
    data = request.get_json(silent=True) or request.form
    name = data.get('name', '').strip()
    phone = data.get('phone', '').strip()
    address = data.get('address', '').strip()
    payment_method = data.get('payment', '').strip()
    cart = data.get('cart') or []
    subtotal = float(data.get('subtotal', 0))
    delivery = float(data.get('delivery', 0))
    total = float(data.get('total', 0))

    if not name or not phone or not address or not payment_method or not cart:
        return jsonify(error='All order fields are required'), 400

    cart_json = json.dumps(cart)
    user_email = session.get('user_email')
    order_number = f"ORD-{int(time.time() * 1000)}"
    delivery_option = data.get('delivery_option') or data.get('order_source') or 'restaurant'
    order_source = data.get('order_source') or data.get('delivery_option') or delivery_option

    # Insert order and get the ID
    order_id = run_modification(
        'INSERT INTO orders (user_email, order_number, customer_name, phone, address, payment_method, subtotal, delivery, total, cart_json, delivery_option, order_source, payment_status, order_status) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
        (user_email, order_number, name, phone, address, payment_method, subtotal, delivery, total, cart_json, delivery_option, order_source, 'pending', 'received')
    )
    
    # Clear user's cart after order is placed
    if user_email:
        run_modification('DELETE FROM user_carts WHERE user_email = %s', (user_email,))

    return jsonify(success=True, message='Order created successfully', order={'id': order_id, 'order_number': order_number})


@app.route('/api/orders', methods=['GET'])
def get_orders():
    user_email = session.get('user_email')
    if not user_email:
        return jsonify(orders=[]), 401
    
    cnx = get_db_connection()
    cursor = cnx.cursor(dictionary=True)
    cursor.execute('SELECT id, order_number, customer_name, phone, address, payment_method, subtotal, delivery, total, cart_json, delivery_option, order_source, payment_status, order_status, created_at FROM orders WHERE user_email = %s ORDER BY created_at DESC LIMIT 10', (user_email,))
    orders = cursor.fetchall()
    cursor.close()
    cnx.close()
    
    # Parse cart_json to items for each order
    for order in orders:
        try:
            order['items'] = json.loads(order['cart_json']) if order['cart_json'] else []
        except:
            order['items'] = []
        # Remove cart_json from response as it's now parsed into items
        del order['cart_json']
    
    return jsonify(orders=orders)


@app.route('/api/orders/<int:order_id>', methods=['PUT'])
def update_order(order_id):
    user_email = session.get('user_email')
    if not user_email:
        return jsonify(error='Not logged in'), 401
    
    data = request.get_json()
    payment_status = data.get('payment_status')
    order_status = data.get('order_status')
    
    if not payment_status and not order_status:
        return jsonify(error='Nothing to update'), 400
    
    # Verify order belongs to user
    order = query_one('SELECT user_email FROM orders WHERE id = %s', (order_id,))
    if not order or order['user_email'] != user_email:
        return jsonify(error='Order not found or unauthorized'), 404
    
    if payment_status:
        run_modification('UPDATE orders SET payment_status = %s WHERE id = %s', (payment_status, order_id))
    
    if order_status:
        run_modification('UPDATE orders SET order_status = %s WHERE id = %s', (order_status, order_id))
    
    return jsonify(success=True, message='Order updated successfully')


@app.route('/api/admin/orders/<int:order_id>', methods=['PUT'])
def admin_update_order(order_id):
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    data = request.get_json()
    order_status = data.get('order_status')
    
    if not order_status:
        return jsonify(error='Order status is required'), 400
    
    # Validate status
    valid_statuses = ['received', 'preparing', 'out for delivery', 'delivered']
    if order_status.lower() not in valid_statuses:
        return jsonify(error='Invalid order status'), 400
    
    run_modification('UPDATE orders SET order_status = %s WHERE id = %s', (order_status, order_id))
    return jsonify(success=True, message='Order status updated successfully')


@app.route('/api/feedback', methods=['GET', 'POST'])
@app.route('/api/feedback/<int:feedback_id>', methods=['DELETE'])
def handle_feedback(feedback_id=None):
    if request.method == 'GET':
        # Admin-only endpoint to get all feedback
        if not session.get('is_admin'):
            return jsonify(error='Admin access required'), 403
        
        cnx = get_db_connection()
        cursor = cnx.cursor(dictionary=True)
        cursor.execute('SELECT * FROM feedback ORDER BY created_at DESC')
        feedback = cursor.fetchall()
        cursor.close()
        cnx.close()
        
        return jsonify(feedback)
    
    elif request.method == 'POST':
        # User feedback submission and rating-only submissions from rating.html
        data = request.get_json() or {}
        order_number = data.get('order_number', '').strip()
        customer_name = data.get('name', '').strip()
        customer_email = data.get('email', '').strip()
        rating = data.get('rating')
        feedback_text = data.get('feedback', '').strip()

        try:
            rating = int(rating)
        except (TypeError, ValueError):
            rating = None

        if rating is None and not feedback_text:
            return jsonify(error='Rating or feedback required'), 400

        if feedback_text and (not customer_name or not customer_email):
            return jsonify(error='Name and email required for feedback'), 400

        run_modification(
            'INSERT INTO feedback (order_number, customer_name, customer_email, rating, feedback_text) VALUES (%s, %s, %s, %s, %s)',
            (
                order_number,
                customer_name if customer_name else None,
                customer_email if customer_email else None,
                rating if rating is not None else None,
                feedback_text if feedback_text else None
            )
        )

        return jsonify(success=True, message='Feedback submitted successfully')
    
    elif request.method == 'DELETE' and feedback_id:
        # Admin-only delete feedback
        if not session.get('is_admin'):
            return jsonify(error='Admin access required'), 403
        
        run_modification('DELETE FROM feedback WHERE id = %s', (feedback_id,))
        return jsonify(success=True, message='Feedback deleted successfully')


@app.route('/api/delivery-partners', methods=['GET'])
def get_delivery_partners():
    if not session.get('is_admin'):
        return jsonify(error='Admin access required'), 403
    
    # List of random delivery partner names
    partner_names = [
        'Raj Kumar',
        'Priya Singh',
        'Anil Verma',
        'Shreya Patel',
        'Vikram Rao',
        'Neha Sharma',
        'Rohan Gupta',
        'Divya Nair',
        'Arjun Reddy',
        'Pooja Desai'
    ]
    
    # Return 8-10 random partners with specific status distribution
    import random
    selected_count = random.randint(8, 10)
    selected_partners = random.sample(partner_names, selected_count)
    
    partners = []
    # Assign specific statuses: 2 Busy, 3 On Delivery, rest Available
    statuses = ['Busy'] * 2 + ['On Delivery'] * 3 + ['Available'] * (selected_count - 5)
    random.shuffle(statuses)
    
    for idx, name in enumerate(selected_partners, 1):
        status = statuses[idx-1] if idx <= len(statuses) else 'Available'
        partners.append({
            'id': idx,
            'name': name,
            'phone': f'98{random.randint(10000000, 99999999)}',
            'status': status,
            'deliveries_today': random.randint(0, 15),
            'rating': round(random.uniform(3.5, 5.0), 1)
        })
    
    return jsonify(partners)

@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify(success=True, message='Logged out successfully')


@app.route('/')
def root():
    return send_from_directory(BASE_DIR, 'logo.html')

@app.route('/<path:path>')
def serve_file(path):
    requested = os.path.join(BASE_DIR, path)
    if os.path.isfile(requested):
        return send_from_directory(BASE_DIR, path)
    if os.path.isdir(requested):
        return send_from_directory(BASE_DIR, 'login.html')
    return send_from_directory(BASE_DIR, 'login.html')


@app.after_request
def add_no_cache_headers(response):
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    # Add CORS headers for local development
    origin = request.headers.get('Origin')
    if origin in ('http://localhost:5000', 'http://127.0.0.1:5000'):
        response.headers['Access-Control-Allow-Origin'] = origin
    response.headers['Access-Control-Allow-Credentials'] = 'true'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    return response


if __name__ == '__main__':
    initialize_database()
    app.run(host='0.0.0.0', port=5000, debug=True)

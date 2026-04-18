import csv
import datetime
import io
import mysql.connector
import uuid
import zipfile
import qrcode
import os
from dotenv import load_dotenv
from contextlib import contextmanager
from flask import Flask, render_template, request, redirect, url_for, jsonify, flash, send_file, session
from flask_socketio import SocketIO, emit, disconnect
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash
from mysql.connector import pooling

# Load environment variables
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'fallback-secret-key')
socketio = SocketIO(app, async_mode='threading')

# --- CONFIGURATION ---
db_config = {
    "host": os.getenv("DB_HOST", "localhost"),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD"),
    "database": os.getenv("DB_NAME"),
    "auth_plugin": "mysql_native_password"
}

def initialize_database():
    """Ensure database existence and create tables."""
    # Connect without database first
    config = db_config.copy()
    db_name = config.pop("database")
    
    conn = mysql.connector.connect(**config)
    cursor = conn.cursor()
    try:
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS {db_name}")
        cursor.execute(f"USE {db_name}")

        # Clean Schema Creation: Volunteers
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS volunteers (
                v_id VARCHAR(20) PRIMARY KEY,
                reg_no VARCHAR(50),
                name VARCHAR(100),
                class VARCHAR(50),
                phone VARCHAR(20),
                email VARCHAR(100),
                status ENUM('Free', 'Busy') DEFAULT 'Free',
                qr_id VARCHAR(50) UNIQUE
            )
        """)

        # Clean Schema Creation: Guests
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS guests (
                g_id VARCHAR(20) PRIMARY KEY,
                g_name VARCHAR(100),
                g_phone VARCHAR(20),
                company VARCHAR(100),
                designation VARCHAR(100),
                email VARCHAR(100),
                assigned_v_id VARCHAR(20),
                arrival_time DATETIME,
                status ENUM('Waiting', 'Assigned', 'Completed') DEFAULT 'Waiting',
                FOREIGN KEY (assigned_v_id) REFERENCES volunteers(v_id)
            )
        """)

        # Clean Schema Creation: Users
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INT AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(50) UNIQUE,
                password VARCHAR(255),
                logged ENUM('yes', 'no') DEFAULT 'no'
            )
        """)

        # Admin Seeding
        cursor.execute("SELECT id FROM users WHERE username = 'admin'")
        if not cursor.fetchone():
            hashed_admin = generate_password_hash('admin')
            cursor.execute("INSERT INTO users (username, password) VALUES ('admin', %s)", (hashed_admin,))
        
        conn.commit()
    finally:
        cursor.close()
        conn.close()

# Run DB Initialization before Pool setup
initialize_database()

# --- DB POOL ---
db_pool = pooling.MySQLConnectionPool(
    pool_name="db_pool",
    pool_size=10,
    **db_config
)

# --- SQL CONSTANTS ---
# Standard fields for consistency across all queries
VOLUNTEER_FIELDS = "v_id, reg_no, name, class, phone, email, status, CASE WHEN qr_id IS NOT NULL THEN 1 ELSE 0 END AS has_card"
GUEST_FIELDS = "g_id, g_name, g_phone, company, designation, email, assigned_v_id, arrival_time, status"

# --- HELPERS ---

@contextmanager
def get_db(dictionary=True):
    """Resource-safe database connection context manager using pooling."""
    conn = db_pool.get_connection()
    cursor = conn.cursor(dictionary=dictionary)
    try:
        yield conn, cursor
        conn.commit()
    finally:
        cursor.close()
        conn.close() # Returns connectivity back to the pool

def get_next_id(prefix, table, id_col):
    """Optimized SQL-based next ID generator."""
    # Prefix length + 2 (for the hyphen) gives start of numeric part
    offset = len(prefix) + 2
    with get_db(dictionary=False) as (conn, cursor):
        query = f"SELECT MAX(CAST(SUBSTRING({id_col}, {offset}) AS UNSIGNED)) FROM {table}"
        cursor.execute(query)
        result = cursor.fetchone()
        max_id = result[0] if result and result[0] is not None else 100
        return f"{prefix}-{max_id + 1}"

def parse_csv_metadata(file):
    """Helper to decode and strip whitespace from CSV headers."""
    stream = io.StringIO(file.stream.read().decode("utf-8-sig"), newline=None)
    csv_input = csv.DictReader(stream)
    if csv_input.fieldnames:
        csv_input.fieldnames = [field.strip() for field in csv_input.fieldnames]
    return csv_input

# --- AUTH HELPERS ---

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            return redirect(url_for('login_page'))
        return f(*args, **kwargs)
    return decorated_function

# --- SOCKET USER MAPPING ---
# To handle automatic logout on tab close
# Multi-session tracking: Only reset 'logged' status when the LAST tab/device disconnects
user_sids = {} # {sid: username}
user_conn_counts = {} # {username: count}

@socketio.on('connect')
def handle_connect():
    if 'user' in session:
        username = session['user']
        user_sids[request.sid] = username
        user_conn_counts[username] = user_conn_counts.get(username, 0) + 1

@socketio.on('disconnect')
def handle_disconnect():
    username = user_sids.pop(request.sid, None)
    if username:
        user_conn_counts[username] = user_conn_counts.get(username, 0) - 1
        if user_conn_counts[username] <= 0:
            user_conn_counts.pop(username, None)
            with get_db() as (conn, cursor):
                cursor.execute("UPDATE users SET logged = 'no' WHERE username = %s", (username,))
            print(f"Last session for {username} closed. Auto-logout triggered.")

# --- ROUTES ---

@app.route('/login', methods=['GET', 'POST'])
def login_page():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        with get_db() as (conn, cursor):
            cursor.execute("SELECT * FROM users WHERE username = %s", (username,))
            user = cursor.fetchone()
            
            is_valid = False
            if user:
                if check_password_hash(user['password'], password):
                    is_valid = True
                elif user['password'] == password:
                    # Smart login migration: upgrade plain-text to hash on successful match
                    is_valid = True
                    new_hash = generate_password_hash(password)
                    cursor.execute("UPDATE users SET password = %s WHERE username = %s", (new_hash, username))

            if is_valid:
                # Admin is exempt from the single-device restriction
                if username != 'admin' and user['logged'] == 'yes':
                    flash("Account already active on another device.", "login_error")
                    return render_template('login.html')
                if username != 'admin':
                    cursor.execute("UPDATE users SET logged = 'yes' WHERE username = %s", (username,))
                session['user'] = username
                session['is_admin'] = (username == 'admin')
                return redirect(url_for('index'))
            else:
                flash("Invalid username or password.", "login_error")
    return render_template('login.html')

@app.route('/logout')
def logout():
    username = session.pop('user', None)
    session.pop('is_admin', None)
    if username:
        with get_db() as (conn, cursor):
            cursor.execute("UPDATE users SET logged = 'no' WHERE username = %s", (username,))
    return redirect(url_for('login_page'))

@app.route('/')
@login_required
def index():
    return render_template('index1.html', user=session.get('user'), is_admin=session.get('is_admin'))

@app.route('/volunteer')
def volunteer_portal():
    return render_template('volunteer.html')

@app.route('/api/debug/schema')
def debug_schema():
    with get_db(dictionary=False) as (conn, cursor):
        cursor.execute("""
            SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, EXTRA
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'guests'
        """)
        cols = cursor.fetchall()
        return jsonify([{"column": r[0], "data_type": r[1], "column_type": r[2], "extra": r[3]} for r in cols])

# --- VOLUNTEER ACTIONS ---

@app.route('/register_volunteer', methods=['POST'])
def register_volunteer():
    v_name = request.form.get('name')
    phone = request.form.get('phone')
    if not v_name or not phone:
        return "Missing Name or Phone", 400

    try:
        v_id = get_next_id("V", "volunteers", "v_id")
        fields = (v_id, v_name, phone, request.form.get('reg_no'), request.form.get('class'), request.form.get('email'))
        with get_db() as (conn, cursor):
            query = "INSERT INTO volunteers (v_id, name, phone, status, reg_no, class, email) VALUES (%s, %s, %s, 'Free', %s, %s, %s)"
            cursor.execute(query, fields)
            
        socketio.emit('volunteers_updated')
        flash(f"Volunteer {v_name} registered successfully! (ID: {v_id})", "success")
        return redirect(url_for('index'))
    except mysql.connector.Error as err:
        return f"Database Error: {err}"

@app.route('/upload_volunteers', methods=['POST'])
def upload_volunteers():
    if 'file' not in request.files:
        flash("No file uploaded", "upload_error")
        return redirect(url_for('index'))
    file = request.files['file']
    if not file.filename.endswith('.csv'):
        flash("Invalid file extension", "upload_error")
        return redirect(url_for('index'))

    try:
        csv_input = parse_csv_metadata(file)
        required_cols = ['Reg_no', 'Name', 'Class', 'Phone', 'Email']
        if not all(col in (csv_input.fieldnames or []) for col in required_cols):
            flash(f"CSV Headers Mismatch! Required columns: {required_cols}", "upload_error")
            return redirect(url_for('index'))

        added_count = 0
        with get_db() as (conn, cursor):
            # Using current_max here to avoid a query for every row
            cursor.execute("SELECT MAX(CAST(SUBSTRING(v_id, 3) AS UNSIGNED)) FROM volunteers")
            res = cursor.fetchone()
            current_max = res['MAX(CAST(SUBSTRING(v_id, 3) AS UNSIGNED))'] if res and res['MAX(CAST(SUBSTRING(v_id, 3) AS UNSIGNED))'] else 100
            
            data_to_insert = []
            for row in csv_input:
                name = row.get('Name', "").strip().title()
                if not name: continue
                current_max += 1
                data_to_insert.append((f"V-{current_max}", name, row.get('Phone'), row.get('Reg_no'), row.get('Class'), row.get('Email')))
                added_count += 1
            
            if data_to_insert:
                query = "INSERT INTO volunteers (v_id, name, phone, status, reg_no, class, email) VALUES (%s, %s, %s, 'Free', %s, %s, %s)"
                cursor.executemany(query, data_to_insert)

        socketio.emit('volunteers_updated')
        flash(f"Bulk upload successful! Added {added_count} records.", "upload_success")
        return redirect(url_for('index'))
    except Exception as err:
        flash(f"Upload Error: {err}", "upload_error")
        return redirect(url_for('index'))

@app.route('/api/volunteers')
@login_required
def get_volunteers():
    try:
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT {VOLUNTEER_FIELDS} FROM volunteers")
            return jsonify(cursor.fetchall())
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/search')
def search_volunteers():
    query = request.args.get('q', '').strip()
    unlinked_only = request.args.get('unlinked_only') == 'true'
    if not query: return jsonify([])
    try:
        with get_db() as (conn, cursor):
            sql = f"SELECT {VOLUNTEER_FIELDS} FROM volunteers WHERE (name LIKE %s OR v_id LIKE %s OR reg_no LIKE %s)"
            if unlinked_only:
                sql += " AND qr_id IS NULL"
            sql += " LIMIT 50"
            val = f"%{query}%"
            cursor.execute(sql, (val, val, val))
            return jsonify(cursor.fetchall())
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/by_qr/<qr_code>', methods=['GET'])
def get_volunteer_by_qr(qr_code):
    try:
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT {VOLUNTEER_FIELDS} FROM volunteers WHERE qr_id = %s", (qr_code,))
            vol = cursor.fetchone()
            return jsonify(vol) if vol else (jsonify({"error": "No volunteer linked to this QR Card."}), 404)
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/by_id/<v_id>', methods=['GET'])
def get_volunteer_by_id(v_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT {VOLUNTEER_FIELDS} FROM volunteers WHERE v_id = %s", (v_id,))
            vol = cursor.fetchone()
            return jsonify(vol) if vol else (jsonify({"error": "Volunteer not found"}), 404)
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/<v_id>/unlink_qr', methods=['POST'])
def unlink_volunteer_qr(v_id):
    scanned_qr = request.json.get('qr_code', '').strip()
    if not scanned_qr: return jsonify({"error": "Missing QR scan data."}), 400
    try:
        with get_db() as (conn, cursor):
            cursor.execute("SELECT qr_id, status FROM volunteers WHERE v_id = %s", (v_id,))
            vol = cursor.fetchone()
            if not vol: return jsonify({"error": "Not found."}), 404
            if not vol['qr_id']: return jsonify({"error": "No linked card."}), 400
            if vol['qr_id'] != scanned_qr: return jsonify({"error": "QR mismatch!"}), 403
            if vol['status'] == 'Busy': return jsonify({"error": "Volunteer is currently Busy."}), 403
            cursor.execute("UPDATE volunteers SET qr_id = NULL WHERE v_id = %s", (v_id,))
            
        socketio.emit('volunteers_updated')
        return jsonify({"message": "Successfully unlinked ID card."})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/<v_id>', methods=['DELETE'])
def delete_volunteer(v_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute("DELETE FROM volunteers WHERE v_id = %s", (v_id,))
        socketio.emit('volunteers_updated')
        return jsonify({"message": "Deleted successfully"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/bulk_delete', methods=['POST'])
def bulk_delete_volunteers():
    ids = request.json.get('ids', [])
    if not ids: return jsonify({"error": "No IDs"}), 400
    try:
        placeholders = ','.join(['%s'] * len(ids))
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT status, v_id FROM volunteers WHERE v_id IN ({placeholders})", tuple(ids))
            busy_ids = [v['v_id'] for v in cursor.fetchall() if v['status'] == 'Busy']
            if busy_ids: return jsonify({"error": f"Cannot delete Busy volunteers: {busy_ids}"}), 400
            cursor.execute(f"DELETE FROM volunteers WHERE v_id IN ({placeholders})", tuple(ids))
            count = cursor.rowcount
            
        socketio.emit('volunteers_updated')
        return jsonify({"message": f"Deleted {count} volunteers"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/volunteers/<v_id>/toggle', methods=['POST'])
def toggle_volunteer_status(v_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute("SELECT status FROM volunteers WHERE v_id = %s", (v_id,))
            row = cursor.fetchone()
            if not row: return jsonify({"error": "Not found"}), 404
            new_status = 'Busy' if row['status'] == 'Free' else 'Free'
            cursor.execute("UPDATE volunteers SET status = %s WHERE v_id = %s", (new_status, v_id))
            
        socketio.emit('volunteers_updated')
        return jsonify({"status": new_status})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

# --- GUEST ACTIONS ---

@app.route('/register_guest', methods=['POST'])
def register_guest():
    g_name = request.form.get('g_name')
    g_phone = request.form.get('g_phone')
    if not g_name or not g_phone: return "Missing Name or Phone", 400
    try:
        g_id = get_next_id("G", "guests", "g_id")
        fields = (g_id, g_name, g_phone, request.form.get('company'), request.form.get('designation'), request.form.get('email'))
        with get_db() as (conn, cursor):
            query = "INSERT INTO guests (g_id, g_name, g_phone, company, designation, email) VALUES (%s, %s, %s, %s, %s, %s)"
            cursor.execute(query, fields)
            
        socketio.emit('guests_updated')
        flash(f"Guest {g_name} registered successfully! (ID: {g_id})", "guest_success")
        return redirect(url_for('index'))
    except mysql.connector.Error as err:
        return f"Database Error: {err}"

@app.route('/api/guests/register', methods=['POST'])
def api_register_guest():
    data = request.json
    g_name = data.get('g_name', '').strip()
    g_phone = data.get('g_phone', '').strip()
    if not g_name or not g_phone:
        return jsonify({"error": "Missing Name or Phone"}), 400
    try:
        g_id = get_next_id("G", "guests", "g_id")
        fields = (g_id, g_name, g_phone, data.get('company'), data.get('designation'), data.get('email'))
        with get_db() as (conn, cursor):
            query = "INSERT INTO guests (g_id, g_name, g_phone, company, designation, email) VALUES (%s, %s, %s, %s, %s, %s)"
            cursor.execute(query, fields)
            
        socketio.emit('guests_updated')
        return jsonify({
            "success": True, 
            "g_id": g_id, 
            "g_name": g_name, 
            "company": data.get('company'),
            "g_phone": g_phone
        })
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/upload_guests', methods=['POST'])
def upload_guests():
    if 'file' not in request.files:
        flash("No file uploaded", "upload_error")
        return redirect(url_for('index'))
    file = request.files['file']
    if not file.filename.endswith('.csv'):
        flash("Invalid file extension", "upload_error")
        return redirect(url_for('index'))
    try:
        csv_input = parse_csv_metadata(file)
        if not csv_input.fieldnames:
            flash("Empty CSV file", "upload_error")
            return redirect(url_for('index'))
        required_cols = ['Name', 'Company', 'Designation', 'Phone', 'Email']
        if not all(col in csv_input.fieldnames for col in required_cols):
            flash(f"CSV Headers Mismatch! Required columns: {required_cols}", "upload_error")
            return redirect(url_for('index'))

        added_count = 0
        with get_db() as (conn, cursor):
            cursor.execute("SELECT MAX(CAST(SUBSTRING(g_id, 3) AS UNSIGNED)) FROM guests")
            res = cursor.fetchone()
            current_max = res['MAX(CAST(SUBSTRING(g_id, 3) AS UNSIGNED))'] if res and res['MAX(CAST(SUBSTRING(g_id, 3) AS UNSIGNED))'] else 100
            
            data_to_insert = []
            for row in csv_input:
                name = (row.get('Name') or '').strip().title()
                if not name: continue
                current_max += 1
                data_to_insert.append((f"G-{current_max}", name, row.get('Phone'), row.get('Company'), row.get('Designation'), row.get('Email')))
                added_count += 1
            
            if data_to_insert:
                query = "INSERT INTO guests (g_id, g_name, g_phone, company, designation, email) VALUES (%s, %s, %s, %s, %s, %s)"
                cursor.executemany(query, data_to_insert)

        socketio.emit('guests_updated')
        flash(f"Bulk upload successful! Added {added_count} guest records.", "guest_upload_success")
        return redirect(url_for('index'))
    except Exception as err:
        flash(f"Upload Error: {err}", "upload_error")
        return redirect(url_for('index'))

@app.route('/api/guests')
@login_required
def get_guests():
    try:
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT {GUEST_FIELDS} FROM guests")
            guests = cursor.fetchall()
            for g in guests:
                if g.get('arrival_time'):
                    g['arrival_time'] = g['arrival_time'].strftime('%I:%M %p')
            return jsonify(guests)
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/search')
def search_guests():
    query = request.args.get('q', '').strip()
    unassigned_only = request.args.get('unassigned_only') == 'true'
    if not query: return jsonify([])
    try:
        with get_db() as (conn, cursor):
            sql = f"SELECT {GUEST_FIELDS} FROM guests WHERE (g_name LIKE %s OR g_id LIKE %s OR company LIKE %s) LIMIT 50"
            val = f"%{query}%"
            cursor.execute(sql, (val, val, val))
            guests = cursor.fetchall()
            for g in guests:
                if g.get('arrival_time'):
                    g['arrival_time'] = g['arrival_time'].strftime('%I:%M %p')
            return jsonify(guests)
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/assign_volunteer', methods=['POST'])
def assign_volunteer():
    data = request.json
    g_id, qr_code = data.get('g_id'), data.get('qr_code')
    if not g_id or not qr_code: return jsonify({"error": "Missing parameters"}), 400
    try:
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT {VOLUNTEER_FIELDS} FROM volunteers WHERE qr_id = %s", (qr_code,))
            vol = cursor.fetchone()
            if not vol: return jsonify({"error": "Volunteer not found with this ID card."}), 404
            if vol['status'] == 'Busy':
                return jsonify({"error": f"Volunteer {vol['name']} is currently busy with another guest."}), 400
            
            arrival_time = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            cursor.execute("UPDATE guests SET assigned_v_id = %s, status = 'Assigned', arrival_time = %s WHERE g_id = %s", (vol['v_id'], arrival_time, g_id))
            cursor.execute("UPDATE volunteers SET status = 'Busy' WHERE v_id = %s", (vol['v_id'],))
            cursor.execute("SELECT g_name FROM guests WHERE g_id = %s", (g_id,))
            g_row = cursor.fetchone()
            g_name = g_row['g_name'] if g_row else f"Guest #{g_id}"
            
        socketio.emit('guests_updated')
        socketio.emit('volunteers_updated')
        socketio.emit('assignment_notification', {'guest_name': g_name, 'volunteer_name': vol['name']})
        return jsonify({"message": f"Volunteer {vol['name']} assigned to {g_name}!"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/<g_id>/unlink', methods=['POST'])
def unlink_guest(g_id):
    try:
        data = request.json or {}
        new_status = data.get('new_status', 'Waiting')
        with get_db() as (conn, cursor):
            cursor.execute("SELECT assigned_v_id FROM guests WHERE g_id = %s", (g_id,))
            row = cursor.fetchone()
            if not row or not row['assigned_v_id']: return jsonify({"error": "No assigned volunteer."}), 400
            
            cursor.execute("UPDATE volunteers SET status = 'Free' WHERE v_id = %s", (row['assigned_v_id'],))
            
            if new_status == 'Waiting':
                cursor.execute("UPDATE guests SET assigned_v_id = NULL, status = %s, arrival_time = NULL WHERE g_id = %s", (new_status, g_id))
            else:
                # Keep arrival_time if Completed or other statuses
                cursor.execute("UPDATE guests SET assigned_v_id = NULL, status = %s WHERE g_id = %s", (new_status, g_id))
            
        socketio.emit('guests_updated')
        socketio.emit('volunteers_updated')
        return jsonify({"message": f"Successfully unassigned volunteer & marked guest as {new_status}."})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/<g_id>', methods=['DELETE'])
def delete_guest(g_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute("DELETE FROM guests WHERE g_id = %s", (g_id,))
        socketio.emit('guests_updated')
        return jsonify({"message": "Deleted successfully"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/bulk_delete', methods=['POST'])
def bulk_delete_guests():
    ids = request.json.get('ids', [])
    if not ids: return jsonify({"error": "No IDs"}), 400
    try:
        placeholders = ','.join(['%s'] * len(ids))
        with get_db() as (conn, cursor):
            cursor.execute(f"SELECT assigned_v_id FROM guests WHERE g_id IN ({placeholders}) AND assigned_v_id IS NOT NULL", tuple(ids))
            assigned_v_ids = [row['assigned_v_id'] for row in cursor.fetchall()]
            if assigned_v_ids:
                v_placeholders = ','.join(['%s'] * len(assigned_v_ids))
                cursor.execute(f"UPDATE volunteers SET status = 'Free' WHERE v_id IN ({v_placeholders})", tuple(assigned_v_ids))
            cursor.execute(f"DELETE FROM guests WHERE g_id IN ({placeholders})", tuple(ids))
            count = cursor.rowcount
            
        if assigned_v_ids: socketio.emit('volunteers_updated')
        socketio.emit('guests_updated')
        return jsonify({"message": f"Deleted {count} guests"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/<g_id>/mark_completed', methods=['POST'])
def mark_guest_completed(g_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute("UPDATE guests SET status = 'Completed' WHERE g_id = %s", (g_id,))
        socketio.emit('guests_updated')
        return jsonify({"status": "Completed"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/guests/<g_id>/toggle', methods=['POST'])
def toggle_guest_status(g_id):
    try:
        with get_db() as (conn, cursor):
            cursor.execute("SELECT status FROM guests WHERE g_id = %s", (g_id,))
            row = cursor.fetchone()
            if not row: return jsonify({"error": "Not found"}), 404
            
            cycle = {'Waiting': 'Assigned', 'Assigned': 'Completed', 'Completed': 'Waiting'}
            new_status = cycle.get(row['status'], 'Waiting')
            cursor.execute("UPDATE guests SET status = %s WHERE g_id = %s", (new_status, g_id))
            
        socketio.emit('guests_updated')
        return jsonify({"status": new_status})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

# --- QR & ZIP GENERATION ---

@app.route('/generate_qrs', methods=['POST'])
def generate_qrs():
    try:
        count = int(request.form.get('count', 1))
        if not (1 <= count <= 500): return "Choose count between 1-500", 400
        
        memory_file = io.BytesIO()
        with zipfile.ZipFile(memory_file, 'w') as zf:
            for i in range(count):
                code = uuid.uuid4().hex[:6].upper()
                img_io = io.BytesIO()
                qrcode.make(code).save(img_io, format='PNG')
                zf.writestr(f"QR_{i+1}_{code}.png", img_io.getvalue())
        memory_file.seek(0)
        return send_file(memory_file, mimetype='application/zip', as_attachment=True, download_name='QR_Codes.zip')
    except Exception as e:
        return f"Error: {e}", 500

@app.route('/api/volunteers/link_qr', methods=['POST'])
def link_qr():
    data = request.json
    v_id, qr_code = data.get('v_id'), data.get('qr_code')
    if not v_id or not qr_code: return jsonify({"error": "Missing params"}), 400
    try:
        with get_db() as (conn, cursor):
            # 1. Check if QR is already linked to someone else
            cursor.execute("SELECT name FROM volunteers WHERE qr_id = %s AND v_id != %s", (qr_code, v_id))
            existing = cursor.fetchone()
            if existing:
                return jsonify({"error": f"This ID card is already linked to {existing['name']}."}), 400

            # 2. Get current volunteer name for notification
            cursor.execute(f"SELECT {VOLUNTEER_FIELDS} FROM volunteers WHERE v_id = %s", (v_id,))
            row = cursor.fetchone()
            name = row['name'] if row else v_id
            
            # 3. Perform the link
            cursor.execute("UPDATE volunteers SET qr_id = %s WHERE v_id = %s", (qr_code, v_id))
            
        socketio.emit('volunteers_updated')
        socketio.emit('link_notification', {'volunteer_name': name})
        return jsonify({"message": "ID Linked Successfully!"})
    except mysql.connector.Error as err:
        return jsonify({"error": str(err)}), 500

@app.route('/api/users/add', methods=['POST'])
@login_required
def add_new_user():
    if not session.get('is_admin'):
        return jsonify({"error": "Admin privileges required."}), 403
    
    data = request.json
    new_username = data.get('username', '').strip()
    new_password = data.get('password', '').strip()
    admin_verify_password = data.get('admin_password', '').strip()
    
    if not new_username or not new_password:
        return jsonify({"error": "Missing username or password."}), 400
        
    with get_db() as (conn, cursor):
        # 1. Verify admin password again
        cursor.execute("SELECT password FROM users WHERE username = 'admin'")
        admin = cursor.fetchone()
        if not admin or not check_password_hash(admin['password'], admin_verify_password):
            return jsonify({"error": "Invalid admin verification password."}), 403
            
        # 2. Check if user exists
        cursor.execute("SELECT id FROM users WHERE username = %s", (new_username,))
        if cursor.fetchone():
            return jsonify({"error": "Username already exists."}), 400
            
        # 3. Insert new user
        hashed_password = generate_password_hash(new_password)
        cursor.execute("INSERT INTO users (username, password) VALUES (%s, %s)", (new_username, hashed_password))
        
    return jsonify({"message": f"User {new_username} created successfully!"})

@app.route('/api/admin/users', methods=['GET'])
@login_required
def get_system_users():
    if not session.get('is_admin'):
        return jsonify({"error": "Admin access required."}), 403
    
    with get_db() as (conn, cursor):
        cursor.execute("SELECT username FROM users")
        users = cursor.fetchall()
        
    return jsonify({"users": users})

@app.route('/api/admin/users/delete', methods=['POST'])
@login_required
def delete_user():
    if not session.get('is_admin'):
        return jsonify({"error": "Admin access required."}), 403
    
    data = request.json
    target_user = data.get('username')
    
    if target_user == 'admin':
        return jsonify({"error": "Master admin account cannot be deleted."}), 400
        
    with get_db() as (conn, cursor):
        cursor.execute("DELETE FROM users WHERE username = %s", (target_user,))
        # No fetchall here as DELETE does not return a result set
        
    return jsonify({"message": f"User {target_user} removed successfully."})

@app.route('/api/account/change-password', methods=['POST'])
@login_required
def change_password():
    data = request.json
    old_password = data.get('old_password')
    new_password = data.get('new_password')
    confirm_password = data.get('confirm_password')
    
    if not all([old_password, new_password, confirm_password]):
        return jsonify({"error": "All password fields are required."}), 400
        
    if new_password != confirm_password:
        return jsonify({"error": "New passwords do not match."}), 400
        
    username = session.get('user')
    
    with get_db() as (conn, cursor):
        # 1. Verify old password
        cursor.execute("SELECT password FROM users WHERE username = %s", (username,))
        user = cursor.fetchone()
        
        if not user or not check_password_hash(user['password'], old_password):
            return jsonify({"error": "Current password is incorrect."}), 401
            
        # 2. Update password
        hashed_new_password = generate_password_hash(new_password)
        cursor.execute("UPDATE users SET password = %s WHERE username = %s", (hashed_new_password, username))
        
    return jsonify({"message": "Password updated successfully!"})

if __name__ == "__main__":
    socketio.run(app, host='0.0.0.0', port=5000, debug=True, allow_unsafe_werkzeug=True)
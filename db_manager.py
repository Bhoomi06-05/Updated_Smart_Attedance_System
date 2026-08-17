from database.database import get_db_connection
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, datetime


# ─────────────────────────────────────────────
#  TABLE CREATION & SCHEMA MIGRATION
# ─────────────────────────────────────────────

def create_all_tables():
    """Create all required relational tables and seed default admin."""
    conn = get_db_connection()
    cur = conn.cursor()

    # 1. users
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id          INT AUTO_INCREMENT PRIMARY KEY,
            username    VARCHAR(100) NOT NULL UNIQUE,
            password    VARCHAR(255) NOT NULL,
            role        ENUM('admin','staff','student') NOT NULL DEFAULT 'student',
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Ensure role & created_at exist and support 'student'
    try:
        cur.execute("ALTER TABLE users MODIFY COLUMN role ENUM('admin','staff','student') NOT NULL DEFAULT 'student'")
        conn.commit()
    except Exception as e:
        print("[DB Migration] users.role check:", e)

    try:
        cur.execute("SHOW COLUMNS FROM users LIKE 'created_at'")
        if not cur.fetchone():
            cur.execute("ALTER TABLE users ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP")
            conn.commit()
    except Exception as e:
        print("[DB Migration] users.created_at check:", e)

    # 2. staff
    cur.execute("""
        CREATE TABLE IF NOT EXISTS staff (
            id          INT AUTO_INCREMENT PRIMARY KEY,
            user_id     INT NOT NULL,
            staff_id    VARCHAR(50) NOT NULL UNIQUE,
            full_name   VARCHAR(150) NOT NULL,
            email       VARCHAR(150),
            phone       VARCHAR(20),
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # 3. courses
    cur.execute("""
        CREATE TABLE IF NOT EXISTS courses (
            id           INT AUTO_INCREMENT PRIMARY KEY,
            course_code  VARCHAR(50) NOT NULL UNIQUE,
            course_name  VARCHAR(150) NOT NULL,
            description  TEXT,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 4. staff_courses (many-to-many)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS staff_courses (
            id         INT AUTO_INCREMENT PRIMARY KEY,
            staff_id   INT NOT NULL,
            course_id  INT NOT NULL,
            UNIQUE KEY uq_staff_course (staff_id, course_id),
            FOREIGN KEY (staff_id)  REFERENCES staff(id)   ON DELETE CASCADE,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
        )
    """)

    # 5. students
    cur.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id               INT AUTO_INCREMENT PRIMARY KEY,
            student_id       VARCHAR(50) NOT NULL UNIQUE,
            roll_number      VARCHAR(50) NOT NULL,
            full_name        VARCHAR(150) NOT NULL,
            email            VARCHAR(150),
            phone            VARCHAR(20),
            course_id        INT NOT NULL,
            face_registered  TINYINT(1) DEFAULT 0,
            created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE RESTRICT
        )
    """)

    try:
        cur.execute("SHOW COLUMNS FROM students LIKE 'user_id'")
        if not cur.fetchone():
            cur.execute("ALTER TABLE students ADD COLUMN user_id INT NULL")
            conn.commit()
    except Exception as e:
        print("[DB Migration] students.user_id check:", e)

    # 6. face_data
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_data (
            id            INT AUTO_INCREMENT PRIMARY KEY,
            student_id    INT NOT NULL UNIQUE,
            model_path    VARCHAR(255) NOT NULL,
            sample_count  INT DEFAULT 0,
            created_at    DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE
        )
    """)

    # 7. attendance - check for old schema
    try:
        cur.execute("SHOW COLUMNS FROM attendance LIKE 'student_id'")
        if not cur.fetchone():
            cur.execute("DROP TABLE IF EXISTS attendance")
            conn.commit()
    except Exception:
        pass

    cur.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id               INT AUTO_INCREMENT PRIMARY KEY,
            student_id       INT NOT NULL,
            course_id        INT NOT NULL,
            staff_id         INT,
            attendance_date  DATE NOT NULL,
            attendance_time  TIME NOT NULL,
            status           ENUM('Present','Absent') DEFAULT 'Present',
            confidence       FLOAT,
            created_at       DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_attendance (student_id, course_id, attendance_date),
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY (course_id)  REFERENCES courses(id)  ON DELETE CASCADE
        )
    """)

    # Seed default computer courses
    default_courses = [
        ('PY101', 'Python', 'Python Programming, Data Structures & Scripting'),
        ('HTML101', 'HTML', 'HTML5, Web Structure & Semantic Markup'),
        ('CSS101', 'CSS', 'CSS3, Responsive Web Design & Flexbox/Grid'),
        ('JAVA101', 'Java', 'Core Java, OOP Concepts & Application Development'),
        ('C101', 'C', 'C Programming Language, Pointers & Memory Management'),
        ('CPP101', 'C++', 'C++ Object Oriented Programming & Algorithms'),
        ('DS101', 'Data Science', 'Data Analysis, Pandas, NumPy & Visualization'),
        ('WD101', 'Web Development', 'Full Stack Web Development (Frontend & Backend)'),
        ('CS101', 'Cyber Security', 'Network Security, Ethical Hacking & InfoSec'),
        ('AIML101', 'AI/ML', 'Artificial Intelligence & Machine Learning Models'),
    ]

    for code, name, desc in default_courses:
        cur.execute(
            "INSERT IGNORE INTO courses (course_code, course_name, description) VALUES (%s, %s, %s)",
            (code, name, desc)
        )
    conn.commit()

    # Seed default admin account
    cur.execute("SELECT id FROM users WHERE username = 'admin'")
    if not cur.fetchone():
        hashed = generate_password_hash('admin123')
        cur.execute(
            "INSERT INTO users (username, password, role) VALUES (%s, %s, 'admin')",
            ('admin', hashed)
        )
        conn.commit()
        admin_user_id = cur.lastrowid
        cur.execute(
            "INSERT INTO staff (user_id, staff_id, full_name, email) VALUES (%s, %s, %s, %s)",
            (admin_user_id, 'ADM001', 'System Administrator', 'admin@attendance.com')
        )
        conn.commit()
        print("[DB] Default admin seeded: username=admin, password=admin123")

    # Ensure admin staff has access to all courses
    cur.execute("SELECT id FROM staff WHERE user_id = (SELECT id FROM users WHERE username = 'admin' LIMIT 1)")
    admin_staff = cur.fetchone()
    if admin_staff:
        admin_staff_id = admin_staff[0]
        cur.execute("SELECT id FROM courses")
        all_c_ids = cur.fetchall()
        for (c_id,) in all_c_ids:
            cur.execute(
                "INSERT IGNORE INTO staff_courses (staff_id, course_id) VALUES (%s, %s)",
                (admin_staff_id, c_id)
            )
        conn.commit()

    cur.close()
    conn.close()


def create_table():
    create_all_tables()


# ─────────────────────────────────────────────
#  USER / AUTH
# ─────────────────────────────────────────────

def register_user(username, password, role='staff', full_name='', email='', phone='', staff_id_code=''):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        hashed = generate_password_hash(password)
        cur.execute(
            "INSERT INTO users (username, password, role) VALUES (%s, %s, %s)",
            (username, hashed, role)
        )
        conn.commit()
        user_id = cur.lastrowid

        if not staff_id_code:
            staff_id_code = f"STF{user_id:04d}"

        cur.execute(
            "INSERT INTO staff (user_id, staff_id, full_name, email, phone) VALUES (%s, %s, %s, %s, %s)",
            (user_id, staff_id_code, full_name or username, email, phone)
        )
        conn.commit()
        return True
    except Exception as e:
        print("register_user error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def verify_user(username, password):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT u.id, u.username, u.role, "
        "s.id AS staff_db_id, s.full_name AS staff_full_name, "
        "st.id AS student_db_id, st.full_name AS student_full_name "
        "FROM users u "
        "LEFT JOIN staff s ON s.user_id = u.id "
        "LEFT JOIN students st ON (st.user_id = u.id OR st.student_id = u.username) "
        "WHERE u.username = %s",
        (username,)
    )
    user = cur.fetchone()
    cur.close()
    conn.close()
    if user and check_password_hash(_get_password_hash(username), password):
        user['full_name'] = user.get('staff_full_name') or user.get('student_full_name') or user['username']
        return user
    return None


def _get_password_hash(username):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT password FROM users WHERE username = %s", (username,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row['password'] if row else ''


# ─────────────────────────────────────────────
#  STAFF & COURSES CRUD
# ─────────────────────────────────────────────

def get_all_staff():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, u.username, u.role FROM staff s JOIN users u ON u.id = s.user_id ORDER BY s.created_at DESC"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_staff_by_id(staff_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, u.username, u.role FROM staff s JOIN users u ON u.id = s.user_id WHERE s.id = %s",
        (staff_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def update_staff(staff_db_id, full_name, email, phone, course_ids):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE staff SET full_name=%s, email=%s, phone=%s WHERE id=%s",
            (full_name, email, phone, staff_db_id)
        )
        cur.execute("DELETE FROM staff_courses WHERE staff_id = %s", (staff_db_id,))
        for cid in course_ids:
            cur.execute(
                "INSERT IGNORE INTO staff_courses (staff_id, course_id) VALUES (%s, %s)",
                (staff_db_id, cid)
            )
        conn.commit()
        return True
    except Exception as e:
        print("update_staff error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_staff_courses(staff_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT c.* FROM courses c "
        "JOIN staff_courses sc ON sc.course_id = c.id "
        "WHERE sc.staff_id = %s ORDER BY c.course_name",
        (staff_db_id,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def assign_courses_to_staff(staff_db_id, course_ids):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM staff_courses WHERE staff_id = %s", (staff_db_id,))
        for cid in course_ids:
            cur.execute(
                "INSERT IGNORE INTO staff_courses (staff_id, course_id) VALUES (%s, %s)",
                (staff_db_id, cid)
            )
        conn.commit()
        return True
    except Exception as e:
        print("assign_courses error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_all_courses():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM courses ORDER BY course_name")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_course_by_id(course_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM courses WHERE id = %s", (course_id,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def add_course(course_code, course_name, description=''):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO courses (course_code, course_name, description) VALUES (%s, %s, %s)",
            (course_code, course_name, description)
        )
        conn.commit()
        return True
    except Exception as e:
        print("add_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def update_course(course_id, course_code, course_name, description=''):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE courses SET course_code=%s, course_name=%s, description=%s WHERE id=%s",
            (course_code, course_name, description, course_id)
        )
        conn.commit()
        return True
    except Exception as e:
        print("update_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def delete_course(course_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM courses WHERE id = %s", (course_id,))
        conn.commit()
        return True
    except Exception as e:
        print("delete_course error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


# ─────────────────────────────────────────────
#  STUDENTS
# ─────────────────────────────────────────────

def get_all_students(course_id=None, search=None):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    query = (
        "SELECT s.*, c.course_name, c.course_code FROM students s "
        "JOIN courses c ON c.id = s.course_id WHERE 1=1"
    )
    params = []
    if course_id:
        query += " AND s.course_id = %s"
        params.append(course_id)
    if search:
        query += " AND (s.full_name LIKE %s OR s.roll_number LIKE %s OR s.student_id LIKE %s)"
        like = f"%{search}%"
        params.extend([like, like, like])
    query += " ORDER BY s.created_at DESC"
    cur.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_student_by_id(student_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, c.course_name, c.course_code FROM students s "
        "JOIN courses c ON c.id = s.course_id WHERE s.id = %s",
        (student_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def get_student_by_code(student_code):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.*, c.course_name, c.course_code FROM students s "
        "JOIN courses c ON c.id = s.course_id WHERE s.student_id = %s",
        (student_code,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def add_student(student_id, roll_number, full_name, email, phone, course_id, password=None):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        user_id = None
        if password:
            hashed = generate_password_hash(password)
            cur.execute(
                "INSERT INTO users (username, password, role) VALUES (%s, %s, 'student') "
                "ON DUPLICATE KEY UPDATE password=%s",
                (student_id, hashed, hashed)
            )
            conn.commit()
            user_id = cur.lastrowid

        cur.execute(
            "INSERT INTO students (student_id, roll_number, full_name, email, phone, course_id, user_id) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (student_id, roll_number, full_name, email, phone, course_id, user_id)
        )
        conn.commit()
        new_id = cur.lastrowid
        return new_id
    except Exception as e:
        print("add_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def update_student(student_db_id, roll_number, full_name, email, phone, course_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "UPDATE students SET roll_number=%s, full_name=%s, email=%s, phone=%s, course_id=%s WHERE id=%s",
            (roll_number, full_name, email, phone, course_id, student_db_id)
        )
        conn.commit()
        return True
    except Exception as e:
        print("update_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def delete_student(student_db_id):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM students WHERE id = %s", (student_db_id,))
        conn.commit()
        return True
    except Exception as e:
        print("delete_student error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def mark_face_registered(student_db_id, model_path, sample_count):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE students SET face_registered=1 WHERE id=%s", (student_db_id,))
        cur.execute(
            "INSERT INTO face_data (student_id, model_path, sample_count) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE model_path=%s, sample_count=%s, created_at=NOW()",
            (student_db_id, model_path, sample_count, model_path, sample_count)
        )
        conn.commit()
        return True
    except Exception as e:
        print("mark_face_registered error:", e)
        conn.rollback()
        return False
    finally:
        cur.close()
        conn.close()


def get_face_registered_students():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT s.id, s.full_name, s.roll_number, s.course_id, fd.model_path "
        "FROM students s JOIN face_data fd ON fd.student_id = s.id "
        "WHERE s.face_registered = 1"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


# ─────────────────────────────────────────────
#  ATTENDANCE
# ─────────────────────────────────────────────

def mark_attendance(student_db_id, course_id, staff_db_id, confidence=None):
    today = date.today()
    now_time = datetime.now().strftime('%H:%M:%S')
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO attendance (student_id, course_id, staff_id, attendance_date, attendance_time, status, confidence) "
            "VALUES (%s, %s, %s, %s, %s, 'Present', %s)",
            (student_db_id, course_id, staff_db_id, today, now_time, confidence)
        )
        conn.commit()
        return 'marked'
    except Exception as e:
        err = str(e)
        if 'Duplicate entry' in err or '1062' in err:
            return 'duplicate'
        print("mark_attendance error:", e)
        conn.rollback()
        return 'error'
    finally:
        cur.close()
        conn.close()


def get_recent_attendance(limit=20):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT a.*, s.full_name, s.roll_number, c.course_name "
        "FROM attendance a "
        "JOIN students s ON s.id = a.student_id "
        "JOIN courses c ON c.id = a.course_id "
        "ORDER BY a.created_at DESC LIMIT %s",
        (limit,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_attendance_report(course_id=None, student_id=None, start_date=None, end_date=None, status=None):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    query = (
        "SELECT a.*, s.full_name, s.roll_number, c.course_name "
        "FROM attendance a "
        "JOIN students s ON s.id = a.student_id "
        "JOIN courses c ON c.id = a.course_id WHERE 1=1"
    )
    params = []
    if course_id:
        query += " AND a.course_id = %s"
        params.append(course_id)
    if student_id:
        query += " AND a.student_id = %s"
        params.append(student_id)
    if start_date:
        query += " AND a.attendance_date >= %s"
        params.append(start_date)
    if end_date:
        query += " AND a.attendance_date <= %s"
        params.append(end_date)
    if status:
        query += " AND a.status = %s"
        params.append(status)
    query += " ORDER BY a.attendance_date DESC, a.attendance_time DESC"
    cur.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_today_attendance_by_course(course_id):
    """Return today's attendance records for a specific course with full student & course details."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT a.id, a.student_id, a.course_id, a.attendance_date, a.attendance_time, a.status, a.confidence, "
        "s.full_name, s.roll_number, s.student_id AS student_code, c.course_name, c.course_code "
        "FROM attendance a "
        "JOIN students s ON s.id = a.student_id "
        "JOIN courses c ON c.id = a.course_id "
        "WHERE a.course_id = %s AND a.attendance_date = CURDATE() "
        "ORDER BY a.created_at DESC",
        (course_id,)
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    for r in rows:
        r['attendance_date'] = str(r['attendance_date'])
        r['attendance_time'] = str(r['attendance_time'])
    return rows


def get_course_wise_summary():
    """Return course-wise total student count and attendance count for report headers."""
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute("""
        SELECT c.id, c.course_code, c.course_name,
               (SELECT COUNT(*) FROM students s WHERE s.course_id = c.id) AS total_students,
               (SELECT COUNT(*) FROM attendance a WHERE a.course_id = c.id AND a.status = 'Present') AS total_present,
               (SELECT COUNT(*) FROM attendance a WHERE a.course_id = c.id AND a.attendance_date = CURDATE() AND a.status = 'Present') AS present_today
        FROM courses c
        ORDER BY c.course_name
    """)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_student_attendance_summary(student_db_id):
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) AS present "
        "FROM attendance WHERE student_id = %s",
        (student_db_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    total = row['total'] or 0
    present = int(row['present'] or 0)
    absent = total - present
    pct = round((present / total * 100), 1) if total > 0 else 0
    return {'total': total, 'present': present, 'absent': absent, 'percentage': pct}


# ─────────────────────────────────────────────
#  DASHBOARD METRICS
# ─────────────────────────────────────────────

def get_dashboard_stats():
    conn = get_db_connection()
    cur = conn.cursor(dictionary=True)

    cur.execute("SELECT COUNT(*) AS cnt FROM students")
    total_students = cur.fetchone()['cnt']

    cur.execute("SELECT COUNT(*) AS cnt FROM courses")
    total_courses = cur.fetchone()['cnt']

    cur.execute(
        "SELECT COUNT(DISTINCT student_id) AS cnt FROM attendance WHERE attendance_date = CURDATE() AND status='Present'"
    )
    present_today = cur.fetchone()['cnt']

    cur.execute(
        "SELECT COUNT(*) AS total, SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) AS present "
        "FROM attendance"
    )
    agg = cur.fetchone()
    total_att = agg['total'] or 0
    present_att = int(agg['present'] or 0)
    overall_pct = round((present_att / total_att * 100), 1) if total_att > 0 else 0

    # Trend formatted safely for JSON
    cur.execute("""
        SELECT attendance_date, COUNT(*) AS present_count
        FROM attendance
        WHERE status='Present' AND attendance_date >= CURDATE() - INTERVAL 6 DAY
        GROUP BY attendance_date
        ORDER BY attendance_date
    """)
    trend_raw = [
        {
            'attendance_date': str(r['attendance_date']),
            'present_count': int(r['present_count'] or 0)
        }
        for r in cur.fetchall()
    ]

    # Course stats formatted safely for JSON
    cur.execute("""
        SELECT c.course_name,
               COUNT(a.id) AS total,
               SUM(CASE WHEN a.status='Present' THEN 1 ELSE 0 END) AS present
        FROM courses c
        LEFT JOIN attendance a ON a.course_id = c.id
        GROUP BY c.id, c.course_name
        ORDER BY c.course_name
    """)
    course_stats = [
        {
            'course_name': r['course_name'],
            'total': int(r['total'] or 0),
            'present': int(r['present'] or 0)
        }
        for r in cur.fetchall()
    ]

    cur.close()
    conn.close()

    return {
        'total_students': int(total_students or 0),
        'total_courses': int(total_courses or 0),
        'present_today': int(present_today or 0),
        'overall_pct': overall_pct,
        'trend': trend_raw,
        'course_stats': course_stats,
    }
import io
import csv
import cv2
from functools import wraps
from datetime import date
from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, Response, jsonify, make_response)

from config import SECRET_KEY
from database.db_manager import (
    create_all_tables, verify_user, register_user,
    get_all_courses, get_course_by_id, add_course, update_course, delete_course,
    get_all_staff, get_staff_by_id, update_staff, get_staff_courses, assign_courses_to_staff,
    get_all_students, get_student_by_id, add_student, update_student, delete_student,
    mark_face_registered, get_face_registered_students,
    mark_attendance, get_recent_attendance, get_attendance_report,
    get_student_attendance_summary, get_dashboard_stats
)
from utils.face_utils import (
    decode_base64_image, process_attendance_frame_api,
    add_registration_sample, reset_registration_buffer,
    generate_registration_stream, generate_attendance_stream,
    load_all_recognizers, validate_face_in_frame,
    save_student_face_and_train, extract_face_roi, detect_faces
)

app = Flask(__name__)
app.secret_key = SECRET_KEY

# Ensure tables & seeded admin on launch
try:
    create_all_tables()
except Exception as e:
    print(f"[STARTUP] DB initialization warning: {e}")


# ─────────────────────────────────────────────
#  SECURITY DECORATORS
# ─────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first.', 'error')
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            flash('Access denied. Admin permissions required.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated


# ─────────────────────────────────────────────
#  CORE ROUTES
# ─────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if not username or not password:
            flash('Username and password are required.', 'error')
            return redirect(url_for('login'))
        user = verify_user(username, password)
        if user:
            session['user_id'] = user['id']
            session['username'] = user['username']
            session['role'] = user['role']
            session['staff_db_id'] = user.get('staff_db_id')
            session['full_name'] = user.get('full_name', username)
            flash(f"Welcome back, {user.get('full_name', username)}!", 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password.', 'error')
    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
@admin_required
def register():
    courses = get_all_courses()
    if request.method == 'POST':
        username  = request.form.get('username', '').strip()
        password  = request.form.get('password', '')
        full_name = request.form.get('full_name', '').strip()
        email     = request.form.get('email', '').strip()
        phone     = request.form.get('phone', '').strip()
        role      = request.form.get('role', 'staff')
        course_ids = request.form.getlist('course_ids')

        if not username or not password or not full_name:
            flash('Username, password and full name are required.', 'error')
            return render_template('register.html', courses=courses)

        success = register_user(username, password, role, full_name, email, phone)
        if success:
            if course_ids:
                staff_list = get_all_staff()
                new_staff = next((s for s in staff_list if s['username'] == username), None)
                if new_staff:
                    assign_courses_to_staff(new_staff['id'], [int(c) for c in course_ids])
            flash(f'Staff account "{username}" created successfully!', 'success')
            return redirect(url_for('staff'))
        else:
            flash('Username already exists or registration failed.', 'error')
    return render_template('register.html', courses=courses)


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'success')
    return redirect(url_for('index'))


@app.route('/dashboard')
@login_required
def dashboard():
    try:
        stats = get_dashboard_stats()
    except Exception as e:
        print("Dashboard stats error:", e)
        stats = {
            'total_students': 0, 'total_courses': 0,
            'present_today': 0, 'overall_pct': 0,
            'trend': [], 'course_stats': []
        }
    recent = get_recent_attendance(limit=10)
    return render_template('dashboard.html',
                           username=session.get('full_name', session.get('username')),
                           role=session.get('role'),
                           stats=stats,
                           recent=recent)


# ─────────────────────────────────────────────
#  COURSES
# ─────────────────────────────────────────────

@app.route('/courses')
@login_required
def courses():
    role = session.get('role')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        staff_db_id = session.get('staff_db_id')
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []
        if not course_list:
            course_list = get_all_courses()
    return render_template('courses.html', courses=course_list, role=role)


@app.route('/courses/add', methods=['GET', 'POST'])
@admin_required
def add_course_route():
    if request.method == 'POST':
        code = request.form.get('course_code', '').strip().upper()
        name = request.form.get('course_name', '').strip()
        desc = request.form.get('description', '').strip()
        if not code or not name:
            flash('Course code and name are required.', 'error')
            return render_template('courses_form.html', course=None, action='Add')
        if add_course(code, name, desc):
            flash(f'Course "{name}" added successfully!', 'success')
            return redirect(url_for('courses'))
        else:
            flash('Course code already exists or failed to add.', 'error')
    return render_template('courses_form.html', course=None, action='Add')


@app.route('/courses/edit/<int:course_id>', methods=['GET', 'POST'])
@admin_required
def edit_course(course_id):
    course = get_course_by_id(course_id)
    if not course:
        flash('Course not found.', 'error')
        return redirect(url_for('courses'))
    if request.method == 'POST':
        code = request.form.get('course_code', '').strip().upper()
        name = request.form.get('course_name', '').strip()
        desc = request.form.get('description', '').strip()
        if not code or not name:
            flash('Course code and name are required.', 'error')
            return render_template('courses_form.html', course=course, action='Edit')
        if update_course(course_id, code, name, desc):
            flash('Course updated successfully!', 'success')
            return redirect(url_for('courses'))
        else:
            flash('Failed to update course.', 'error')
    return render_template('courses_form.html', course=course, action='Edit')


@app.route('/courses/delete/<int:course_id>', methods=['POST'])
@admin_required
def delete_course_route(course_id):
    if delete_course(course_id):
        flash('Course deleted successfully.', 'success')
    else:
        flash('Cannot delete — students may be enrolled in this course.', 'error')
    return redirect(url_for('courses'))


# ─────────────────────────────────────────────
#  STAFF (Admin only)
# ─────────────────────────────────────────────

@app.route('/staff')
@admin_required
def staff():
    staff_list = get_all_staff()
    return render_template('staff.html', staff_list=staff_list)


@app.route('/staff/add', methods=['GET', 'POST'])
@admin_required
def add_staff():
    return redirect(url_for('register'))


@app.route('/staff/edit/<int:staff_db_id>', methods=['GET', 'POST'])
@admin_required
def edit_staff(staff_db_id):
    staff_member = get_staff_by_id(staff_db_id)
    if not staff_member:
        flash('Staff member not found.', 'error')
        return redirect(url_for('staff'))
    all_courses = get_all_courses()
    assigned = get_staff_courses(staff_db_id)
    assigned_ids = {c['id'] for c in assigned}

    if request.method == 'POST':
        full_name  = request.form.get('full_name', '').strip()
        email      = request.form.get('email', '').strip()
        phone      = request.form.get('phone', '').strip()
        course_ids = [int(c) for c in request.form.getlist('course_ids')]
        if not full_name:
            flash('Full name is required.', 'error')
        elif update_staff(staff_db_id, full_name, email, phone, course_ids):
            flash('Staff updated successfully!', 'success')
            return redirect(url_for('staff'))
        else:
            flash('Failed to update staff.', 'error')
    return render_template('staff_form.html',
                           staff_member=staff_member,
                           all_courses=all_courses,
                           assigned_ids=assigned_ids)


# ─────────────────────────────────────────────
#  STUDENTS
# ─────────────────────────────────────────────

@app.route('/students')
@login_required
def students():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    course_id = request.args.get('course_id', type=int)
    search = request.args.get('search', '').strip()

    if role == 'admin':
        all_courses = get_all_courses()
    else:
        all_courses = get_staff_courses(staff_db_id) if staff_db_id else []
        if not all_courses:
            all_courses = get_all_courses()

    student_list = get_all_students(
        course_id=course_id,
        search=search if search else None
    )

    if role != 'admin' and course_id:
        allowed_ids = {c['id'] for c in all_courses}
        if course_id in allowed_ids:
            student_list = [s for s in student_list if s['course_id'] in allowed_ids]

    return render_template('students.html',
                           students=student_list,
                           courses=all_courses,
                           selected_course=course_id,
                           search=search,
                           role=role)


# ─────────────────────────────────────────────
#  STUDENTS & REGISTRATION ROUTES
# ─────────────────────────────────────────────

@app.route('/register-student', methods=['GET', 'POST'])
def register_student_route():
    """Public / Direct Student Registration with Face Scanning."""
    course_list = get_all_courses()

    if request.method == 'POST':
        student_id  = request.form.get('student_id', '').strip().upper()
        roll_number = request.form.get('roll_number', '').strip()
        full_name   = request.form.get('full_name', '').strip()
        email       = request.form.get('email', '').strip()
        phone       = request.form.get('phone', '').strip()
        course_id   = request.form.get('course_id', type=int)
        password    = request.form.get('password', '').strip()

        if not all([student_id, roll_number, full_name, course_id]):
            flash('Student ID, roll number, full name and course are required.', 'error')
        else:
            new_id = add_student(student_id, roll_number, full_name, email, phone, course_id, password=password)
            if new_id:
                flash(f'Student "{full_name}" registered successfully! Please login with your Student ID and Password.', 'success')
                if 'user_id' in session:
                    return redirect(url_for('students'))
                return redirect(url_for('login'))
            else:
                flash('Student ID already exists or registration failed.', 'error')

    return render_template('students_form.html',
                           student=None, courses=course_list, action='Register', is_public=('user_id' not in session))


@app.route('/students/add', methods=['GET', 'POST'])
@login_required
def add_student_route():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []
        if not course_list:
            course_list = get_all_courses()

    if request.method == 'POST':
        student_id  = request.form.get('student_id', '').strip().upper()
        roll_number = request.form.get('roll_number', '').strip()
        full_name   = request.form.get('full_name', '').strip()
        email       = request.form.get('email', '').strip()
        phone       = request.form.get('phone', '').strip()
        course_id   = request.form.get('course_id', type=int)
        password    = request.form.get('password', '').strip()

        if not all([student_id, roll_number, full_name, course_id]):
            flash('Student ID, roll number, full name and course are required.', 'error')
        else:
            new_id = add_student(student_id, roll_number, full_name, email, phone, course_id, password=password)
            if new_id:
                flash(f'Student "{full_name}" added successfully!', 'success')
                return redirect(url_for('students'))
            else:
                flash('Student ID already exists or failed to add.', 'error')
    return render_template('students_form.html',
                           student=None, courses=course_list, action='Add', is_public=False)


@app.route('/students/edit/<int:student_db_id>', methods=['GET', 'POST'])
@login_required
def edit_student(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    course_list = get_all_courses() if role == 'admin' else (get_staff_courses(staff_db_id) or get_all_courses())

    if request.method == 'POST':
        roll_number = request.form.get('roll_number', '').strip()
        full_name   = request.form.get('full_name', '').strip()
        email       = request.form.get('email', '').strip()
        phone       = request.form.get('phone', '').strip()
        course_id   = request.form.get('course_id', type=int)
        if not all([roll_number, full_name, course_id]):
            flash('Roll number, full name and course are required.', 'error')
        elif update_student(student_db_id, roll_number, full_name, email, phone, course_id):
            flash('Student updated successfully!', 'success')
            return redirect(url_for('students'))
        else:
            flash('Failed to update student.', 'error')
    return render_template('students_form.html',
                           student=student, courses=course_list, action='Edit', is_public=False)


@app.route('/students/delete/<int:student_db_id>', methods=['POST'])
@login_required
def delete_student_route(student_db_id):
    if delete_student(student_db_id):
        flash('Student deleted.', 'success')
    else:
        flash('Failed to delete student.', 'error')
    return redirect(url_for('students'))


@app.route('/students/<int:student_db_id>')
@login_required
def student_detail(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('students'))
    summary = get_student_attendance_summary(student_db_id)
    records = get_attendance_report(student_id=student_db_id)
    return render_template('student_detail.html',
                           student=student, summary=summary, records=records)


# ─────────────────────────────────────────────
#  FACE REGISTRATION API & ROUTES
# ─────────────────────────────────────────────

@app.route('/register-face')
@login_required
def register_face():
    student_list = get_all_students()
    return render_template('register_face.html', students=student_list)


@app.route('/api/validate-face-frame', methods=['POST'])
def api_validate_face_frame():
    """Validate a camera frame during registration preview."""
    data = request.get_json() or {}
    image_b64 = data.get('image')
    if not image_b64:
        return jsonify({'valid': False, 'message': 'No image received from camera.'}), 400

    frame = decode_base64_image(image_b64)
    result = validate_face_in_frame(frame)
    return jsonify(result)


@app.route('/api/register-face-sample', methods=['POST'])
def api_register_face_sample():
    """Collect sample frame for face registration."""
    data = request.get_json() or {}
    raw_sid = data.get('student_id')
    try:
        student_id = int(raw_sid) if raw_sid is not None else None
    except Exception:
        student_id = None

    if not image_b64 or not student_id:
        return jsonify({'success': False, 'message': 'Missing image or student ID'}), 400

    student = get_student_by_id(student_id)
    if not student:
        return jsonify({'success': False, 'message': 'Student not found'}), 404

    frame = decode_base64_image(image_b64)
    result = add_registration_sample(
        student_id, frame,
        student_name=student['full_name'],
        student_code=student['student_id']
    )

    if result.get('completed'):
        mark_face_registered(student_id, result['model_path'], result['total'])
        # Reload recognizers cache
        face_students = get_face_registered_students()
        load_all_recognizers(face_students)

    return jsonify(result)


@app.route('/api/register-student-with-face', methods=['POST'])
def api_register_student_with_face():
    """Unified API: Create student and save face samples / train model in one atomic call."""
    data = request.get_json() or {}
    student_id_code = data.get('student_id', '').strip().upper()
    roll_number     = data.get('roll_number', '').strip()
    full_name       = data.get('full_name', '').strip()
    email           = data.get('email', '').strip()
    phone           = data.get('phone', '').strip()
    password        = data.get('password', '').strip()
    course_id       = data.get('course_id')
    samples_b64     = data.get('samples', [])
    single_image    = data.get('image')

    if not all([student_id_code, roll_number, full_name, course_id]):
        return jsonify({'success': False, 'message': 'All required student fields must be filled.'}), 400

    try:
        course_id = int(course_id)
    except Exception:
        return jsonify({'success': False, 'message': 'Invalid course selection.'}), 400

    # Ensure at least 1 image/sample
    if not samples_b64 and not single_image:
        return jsonify({'success': False, 'message': 'Face scan is required. Please capture face before submitting.'}), 400

    # Create Student in MySQL
    new_db_id = add_student(student_id_code, roll_number, full_name, email, phone, course_id, password=password if password else None)
    if not new_db_id:
        return jsonify({'success': False, 'message': 'Student ID or Roll Number already exists.'}), 400

    # Process and train face samples
    rois = []
    first_full_frame = None

    images_to_process = samples_b64 if samples_b64 else [single_image]
    for img_b64 in images_to_process:
        frame = decode_base64_image(img_b64)
        if frame is not None:
            if first_full_frame is None:
                first_full_frame = frame
            faces = detect_faces(frame)
            if len(faces) == 1:
                x, y, w, h = faces[0]
                roi = extract_face_roi(frame, x, y, w, h)
                if roi is not None:
                    rois.append(roi)
            elif len(faces) == 0 and frame.shape[0] >= 60 and frame.shape[1] >= 60:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                roi = cv2.resize(gray, (200, 200))
                rois.append(roi)

    if not rois:
        # Delete student since face capture failed
        delete_student(new_db_id)
        return jsonify({'success': False, 'message': 'Could not detect clear face from captured image. Please try again.'}), 400

    # If only 1 sample, augment to at least 5 for LBPH
    if len(rois) < 5:
        rois = rois * (5 // len(rois) + 1)

    model_path, sample_count = save_student_face_and_train(
        new_db_id, full_name, student_id_code, rois, first_full_frame
    )
    mark_face_registered(new_db_id, model_path, sample_count)

    # Reload recognizers cache
    face_students = get_face_registered_students()
    load_all_recognizers(face_students)

    return jsonify({
        'success': True,
        'message': f'Face captured and student "{full_name}" registered successfully!',
        'student_id': new_db_id,
        'redirect_url': url_for('students') if 'user_id' in session else url_for('login')
    })


@app.route('/api/reset-registration/<int:student_db_id>', methods=['POST'])
def api_reset_registration(student_db_id):
    reset_registration_buffer(student_db_id)
    return jsonify({'success': True})


# ─────────────────────────────────────────────
#  FACE RECOGNITION ATTENDANCE
# ─────────────────────────────────────────────

@app.route('/mark-attendance', methods=['GET'])
@login_required
def mark_attendance_page():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        course_list = get_all_courses()
    else:
        course_list = get_staff_courses(staff_db_id) if staff_db_id else []
        if not course_list:
            course_list = get_all_courses()
    selected_course_id = request.args.get('course_id', type=int)
    selected_course = None
    if selected_course_id:
        selected_course = get_course_by_id(selected_course_id)
    return render_template('mark_attendance.html',
                           courses=course_list,
                           selected_course=selected_course,
                           selected_course_id=selected_course_id)


@app.route('/api/today-attendance/<int:course_id>')
@login_required
def api_today_attendance(course_id):
    """Today's marked attendance list for course"""
    today_str = date.today().isoformat()
    records = get_attendance_report(
        course_id=course_id,
        start_date=today_str,
        end_date=today_str,
        status='Present'
    )
    data = [
        {
            'name': r['full_name'],
            'roll': r['roll_number'],
            'time': str(r['attendance_time'])
        }
        for r in records
    ]
    return jsonify(data)


@app.route('/api/process-attendance-frame', methods=['POST'])
@login_required
def api_process_attendance_frame():
    data = request.get_json() or {}
    image_b64 = data.get('image')
    raw_cid = data.get('course_id')
    try:
        course_id = int(raw_cid) if raw_cid is not None else None
    except Exception:
        course_id = None
    staff_db_id = session.get('staff_db_id')

    if not image_b64:
        return jsonify({'faces': [], 'error': 'Missing image data'}), 400

    face_students = get_face_registered_students()
    load_all_recognizers(face_students)

    students_map = {s['id']: s for s in get_all_students()}
    frame = decode_base64_image(image_b64)

    def _mark(student_db_id, cid, sid, confidence):
        return mark_attendance(student_db_id, cid, sid, confidence)

    res = process_attendance_frame_api(frame, course_id, staff_db_id, students_map, _mark)
    return jsonify(res)


@app.route('/video-feed/attendance/<int:course_id>')
@login_required
def video_feed_attendance(course_id):
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role != 'admin':
        assigned = get_staff_courses(staff_db_id) if staff_db_id else []
        allowed_ids = {c['id'] for c in assigned}
        if course_id not in allowed_ids and allowed_ids:
            return "Access denied", 403

    face_students = get_face_registered_students()
    load_all_recognizers(face_students)
    students_map = {s['id']: s for s in get_all_students()}

    def _mark(student_db_id, cid, sid, confidence):
        return mark_attendance(student_db_id, cid, sid, confidence)

    return Response(
        generate_attendance_stream(course_id, staff_db_id, _mark, students_map),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


@app.route('/video-feed/register/<int:student_db_id>')
@login_required
def video_feed_register(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        return "Student not found", 404

    def on_done(success, model_path, count):
        mark_face_registered(student_db_id, model_path, count)

    return Response(
        generate_registration_stream(student_db_id, on_done),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )


# ─────────────────────────────────────────────
#  REPORTS & CSV EXPORT
# ─────────────────────────────────────────────

@app.route('/attendance-report')
@login_required
def attendance_report():
    role = session.get('role')
    staff_db_id = session.get('staff_db_id')
    if role == 'admin':
        all_courses = get_all_courses()
    else:
        all_courses = get_staff_courses(staff_db_id) if staff_db_id else []
        if not all_courses:
            all_courses = get_all_courses()

    course_id  = request.args.get('course_id', type=int)
    student_id = request.args.get('student_id', type=int)
    start_date = request.args.get('start_date') or None
    end_date   = request.args.get('end_date') or None
    status     = request.args.get('status') or None
    export     = request.args.get('export') == 'csv'

    records = get_attendance_report(course_id, student_id, start_date, end_date, status)

    if export:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['Student Name', 'Roll Number', 'Course', 'Date', 'Time', 'Status', 'Confidence'])
        for r in records:
            writer.writerow([
                r['full_name'], r['roll_number'], r['course_name'],
                r['attendance_date'], r['attendance_time'], r['status'],
                r.get('confidence', '')
            ])
        resp = make_response(output.getvalue())
        resp.headers['Content-Type'] = 'text/csv'
        resp.headers['Content-Disposition'] = 'attachment; filename=attendance_report.csv'
        return resp

    student_list = get_all_students(course_id=course_id)
    if role != 'admin':
        allowed_ids = {c['id'] for c in all_courses}
        student_list = [s for s in student_list if s['course_id'] in allowed_ids]

    return render_template('attendance_report.html',
                           records=records,
                           courses=all_courses,
                           students=student_list,
                           course_id=course_id,
                           student_id=student_id,
                           start_date=start_date,
                           end_date=end_date,
                           status=status,
                           role=role)


@app.route('/student-report/<int:student_db_id>')
@login_required
def student_report(student_db_id):
    student = get_student_by_id(student_db_id)
    if not student:
        flash('Student not found.', 'error')
        return redirect(url_for('attendance_report'))
    summary = get_student_attendance_summary(student_db_id)
    records = get_attendance_report(student_id=student_db_id)
    return render_template('student_report.html',
                           student=student, summary=summary, records=records)


# ─────────────────────────────────────────────
#  ERROR HANDLERS
# ─────────────────────────────────────────────

@app.errorhandler(404)
def page_not_found(e):
    return render_template('error.html', code=404, message='Page not found.'), 404


@app.errorhandler(403)
def forbidden(e):
    return render_template('error.html', code=403, message='Access denied.'), 403


@app.errorhandler(500)
def internal_error(e):
    return render_template('error.html', code=500, message='Internal server error. Please try again.'), 500


if __name__ == '__main__':
    app.run(debug=True, threaded=True)
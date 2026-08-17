import os
import cv2
import numpy as np
import base64
import urllib.request
import re
from config import FACE_MODELS_DIR, KNOWN_FACES_DIR, HAAR_CASCADE_PATH, FACE_CONFIDENCE_THRESHOLD, FACE_SAMPLE_COUNT


# ─────────────────────────────────────────────
#  HAAR CASCADE INITIALIZATION
# ─────────────────────────────────────────────

def _ensure_cascade():
    """Ensure Haar cascade XML exists on disk."""
    if not os.path.exists(HAAR_CASCADE_PATH):
        url = (
            "https://raw.githubusercontent.com/opencv/opencv/master/"
            "data/haarcascades/haarcascade_frontalface_default.xml"
        )
        os.makedirs(os.path.dirname(HAAR_CASCADE_PATH), exist_ok=True)
        try:
            urllib.request.urlretrieve(url, HAAR_CASCADE_PATH)
            print(f"[FaceUtils] Downloaded Haar cascade to {HAAR_CASCADE_PATH}")
        except Exception as e:
            print(f"[FaceUtils] Failed to download cascade: {e}")

_ensure_cascade()

_face_cascade = None

def get_face_cascade():
    global _face_cascade
    if _face_cascade is None:
        _face_cascade = cv2.CascadeClassifier(HAAR_CASCADE_PATH)
    return _face_cascade


# ─────────────────────────────────────────────
#  IMAGE & FACE PROCESSING
# ─────────────────────────────────────────────

def decode_base64_image(image_data_uri):
    """Decode a base64 DataURI / base64 string to a BGR OpenCV image."""
    if not image_data_uri:
        return None
    try:
        if ',' in image_data_uri:
            image_data_uri = image_data_uri.split(',', 1)[1]
        image_bytes = base64.b64decode(image_data_uri)
        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        return frame
    except Exception as e:
        print("[FaceUtils] Error decoding base64 image:", e)
        return None


def detect_faces(frame):
    """Detect faces in BGR frame. Returns list of [x, y, w, h]."""
    if frame is None or frame.size == 0:
        return []
    cascade = get_face_cascade()
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = cascade.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(60, 60)
    )
    if len(faces) == 0:
        return []
    return [list(f) for f in faces]


def extract_face_roi(frame, x, y, w, h):
    """Extract and resize face ROI to 200x200 grayscale."""
    if frame is None or frame.size == 0:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    roi = gray[y:y+h, x:x+w]
    if roi.size == 0:
        return None
    roi = cv2.resize(roi, (200, 200))
    return roi


def validate_face_in_frame(frame):
    """
    Validate single face presence and quality for registration.
    Returns: {"valid": bool, "message": str, "faces_count": int, "box": [x,y,w,h] or None}
    """
    if frame is None or frame.size == 0:
        return {
            "valid": False,
            "message": "No frame received from camera.",
            "faces_count": 0,
            "box": None
        }

    faces = detect_faces(frame)
    if len(faces) == 0:
        return {
            "valid": False,
            "message": "No face detected. Please position your face in front of the camera.",
            "faces_count": 0,
            "box": None
        }

    if len(faces) > 1:
        return {
            "valid": False,
            "message": "Multiple faces detected. Please make sure only one person is in front of the camera.",
            "faces_count": len(faces),
            "box": None
        }

    x, y, w, h = faces[0]
    if w < 50 or h < 50:
        return {
            "valid": False,
            "message": "Face is too far. Please move closer to the camera.",
            "faces_count": 1,
            "box": [int(x), int(y), int(w), int(h)]
        }

    return {
        "valid": True,
        "message": "Face detected properly.",
        "faces_count": 1,
        "box": [int(x), int(y), int(w), int(h)]
    }


# ─────────────────────────────────────────────
#  IN-MEMORY LBPH MODEL CACHE
# ─────────────────────────────────────────────

_recognizers = {}

def _load_recognizer(student_db_id, model_path):
    if os.path.exists(model_path):
        try:
            rec = cv2.face.LBPHFaceRecognizer_create()
            rec.read(model_path)
            _recognizers[int(student_db_id)] = rec
        except Exception as e:
            print(f"[FaceUtils] Error loading model for student {student_db_id}: {e}")


def load_all_recognizers(students_with_faces):
    """Load all trained student models into memory cache."""
    _recognizers.clear()
    for s in students_with_faces:
        if s.get('model_path') and os.path.exists(s['model_path']):
            _load_recognizer(s['id'], s['model_path'])
    print(f"[FaceUtils] Loaded {len(_recognizers)} face models into cache.")


def recognize_face(roi):
    """Predict student_db_id from face ROI. Returns (id, confidence) or (None, None)."""
    if roi is None or not _recognizers:
        return None, None

    best_id = None
    best_conf = float('inf')

    for sid, rec in _recognizers.items():
        try:
            label, confidence = rec.predict(roi)
            if confidence < best_conf:
                best_conf = confidence
                best_id = label
        except Exception:
            continue

    if best_conf <= FACE_CONFIDENCE_THRESHOLD and best_id is not None:
        return best_id, round(best_conf, 2)
    return None, None


# ─────────────────────────────────────────────
#  DIRECT FRAME RECOGNITION (Web API)
# ─────────────────────────────────────────────

def process_attendance_frame_api(frame, course_id, staff_db_id, students_map, mark_callback):
    """
    Process a camera frame sent from client browser during attendance.
    Returns: {"faces": [...], "global_message": str, "error": None}
    """
    if frame is None:
        return {"faces": [], "global_message": "Invalid camera frame.", "error": "Invalid frame"}

    faces = detect_faces(frame)
    if len(faces) == 0:
        return {
            "faces": [],
            "global_message": "No face detected.",
            "error": None
        }

    if len(faces) > 1:
        return {
            "faces": [],
            "global_message": "Multiple faces detected. Please keep only one person in front of the camera.",
            "multiple_faces": True,
            "error": None
        }

    results = []

    for (x, y, w, h) in faces:
        roi = extract_face_roi(frame, x, y, w, h)
        if roi is None:
            continue

        student_db_id, confidence = recognize_face(roi)

        if student_db_id is None:
            results.append({
                "box": [int(x), int(y), int(w), int(h)],
                "name": "Unknown Face",
                "roll": "—",
                "status": "unknown",
                "status_text": "Face Not Recognized",
                "message": "Face not recognized. Please register first.",
                "color": "#ef4444"
            })
            continue

        student = students_map.get(int(student_db_id))
        if not student:
            results.append({
                "box": [int(x), int(y), int(w), int(h)],
                "name": "Unknown Student",
                "roll": "—",
                "status": "unknown",
                "status_text": "Student Not Found",
                "message": "Face data found but student record is missing.",
                "color": "#ef4444"
            })
            continue

        # Check course enrollment if course_id is provided
        if course_id and int(student.get('course_id', 0)) != int(course_id):
            results.append({
                "box": [int(x), int(y), int(w), int(h)],
                "student_id": student['id'],
                "name": student['full_name'],
                "roll": student['roll_number'],
                "course": student.get('course_name', 'Other Course'),
                "status": "wrong_course",
                "status_text": "Wrong Course",
                "message": f"{student['full_name']} is not enrolled in this course.",
                "color": "#f59e0b"
            })
            continue

        # Mark attendance in database
        effective_course_id = course_id if course_id else student['course_id']
        mark_res = mark_callback(student_db_id, effective_course_id, staff_db_id, confidence)
        if mark_res == 'marked':
            status_text = "Attendance Marked Successfully"
            color = "#10b981"
            msg = f"Welcome {student['full_name']}! Attendance Marked ✓"
        elif mark_res == 'duplicate':
            status_text = "Attendance Already Marked"
            color = "#3b82f6"
            msg = f"{student['full_name']} - Attendance already marked for today."
        else:
            status_text = "Database Error"
            color = "#ef4444"
            msg = "Could not record attendance in database."

        results.append({
            "box": [int(x), int(y), int(w), int(h)],
            "student_id": student['id'],
            "name": student['full_name'],
            "roll": student['roll_number'],
            "course": student.get('course_name', ''),
            "status": mark_res,
            "status_text": status_text,
            "message": msg,
            "confidence": confidence,
            "color": color
        })

    return {"faces": results, "global_message": "", "error": None}


# ─────────────────────────────────────────────
#  FACE REGISTRATION & STORAGE
# ─────────────────────────────────────────────

def _sanitize_folder_name(name):
    """Clean name for folder storage."""
    clean = re.sub(r'[^a-zA-Z0-9_-]', '_', name.strip())
    return clean or "Student"


def save_student_face_and_train(student_db_id, student_name, student_code, samples, full_frame=None):
    """
    Save face image in static/known_faces/<Student_Name>/face.jpg,
    train LBPH model and save in static/face_models/<student_db_id>.yml.
    """
    os.makedirs(KNOWN_FACES_DIR, exist_ok=True)
    os.makedirs(FACE_MODELS_DIR, exist_ok=True)

    folder_name = f"{_sanitize_folder_name(student_name)}_{_sanitize_folder_name(str(student_code))}"
    student_dir = os.path.join(KNOWN_FACES_DIR, folder_name)
    os.makedirs(student_dir, exist_ok=True)

    # Save representative face image
    face_img_path = os.path.join(student_dir, "face.jpg")
    if full_frame is not None and full_frame.size > 0:
        cv2.imwrite(face_img_path, full_frame)
    elif len(samples) > 0 and samples[0] is not None:
        cv2.imwrite(face_img_path, samples[0])

    # Train LBPH Face Recognizer
    recognizer = cv2.face.LBPHFaceRecognizer_create()
    labels = [int(student_db_id)] * len(samples)
    recognizer.train(samples, np.array(labels))

    model_path = os.path.join(FACE_MODELS_DIR, f"{student_db_id}.yml")
    recognizer.save(model_path)

    # Cache into memory
    _load_recognizer(student_db_id, model_path)

    return model_path, len(samples)


# In-memory registration session buffer: {student_db_id: [roi_1, roi_2, ...]}
_registration_buffers = {}
_registration_frames = {}

def add_registration_sample(student_db_id, frame, student_name="", student_code=""):
    """
    Validate single face in frame, extract ROI, and store in session buffer.
    Returns: {"success": bool, "count": int, "total": int, "message": str, "completed": bool}
    """
    if frame is None:
        return {"success": False, "count": 0, "message": "No frame received from camera.", "completed": False}

    faces = detect_faces(frame)
    if len(faces) == 0:
        current_cnt = len(_registration_buffers.get(student_db_id, []))
        return {"success": False, "count": current_cnt, "message": "No face detected. Please position your face in front of the camera.", "completed": False}
    if len(faces) > 1:
        current_cnt = len(_registration_buffers.get(student_db_id, []))
        return {"success": False, "count": current_cnt, "message": "Multiple faces detected. Please make sure only one person is in front of the camera.", "completed": False}

    x, y, w, h = faces[0]
    roi = extract_face_roi(frame, x, y, w, h)
    if roi is None:
        return {"success": False, "count": len(_registration_buffers.get(student_db_id, [])), "message": "Face image is unclear. Please reposition your face.", "completed": False}

    if student_db_id not in _registration_buffers:
        _registration_buffers[student_db_id] = []
        _registration_frames[student_db_id] = frame.copy()

    _registration_buffers[student_db_id].append(roi)
    current_count = len(_registration_buffers[student_db_id])
    target_count = FACE_SAMPLE_COUNT

    if current_count >= target_count:
        samples = _registration_buffers[student_db_id][:target_count]
        saved_frame = _registration_frames.get(student_db_id, frame)
        model_path, sample_count = save_student_face_and_train(
            student_db_id, student_name or f"student_{student_db_id}", student_code or str(student_db_id),
            samples, saved_frame
        )

        # Clear buffer
        if student_db_id in _registration_buffers:
            del _registration_buffers[student_db_id]
        if student_db_id in _registration_frames:
            del _registration_frames[student_db_id]

        return {
            "success": True,
            "count": target_count,
            "total": target_count,
            "message": "Face captured successfully.",
            "completed": True,
            "model_path": model_path
        }

    return {
        "success": True,
        "count": current_count,
        "total": target_count,
        "message": f"Capturing face sample {current_count}/{target_count}...",
        "completed": False
    }


def reset_registration_buffer(student_db_id):
    if student_db_id in _registration_buffers:
        del _registration_buffers[student_db_id]
    if student_db_id in _registration_frames:
        del _registration_frames[student_db_id]


def open_webcam(camera_index=0):
    """Try opening camera using DirectShow first, then default backend."""
    try:
        cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
        if cap.isOpened():
            return cap
    except Exception:
        pass

    try:
        cap = cv2.VideoCapture(camera_index)
        if cap.isOpened():
            return cap
    except Exception:
        pass

    # Try camera index 1 if 0 failed
    if camera_index == 0:
        try:
            cap = cv2.VideoCapture(1, cv2.CAP_DSHOW)
            if cap.isOpened():
                return cap
        except Exception:
            pass

    return None


def create_error_frame(message="Camera Not Available"):
    """Create a clean 640x480 dark frame with error text when camera is unavailable."""
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    # Dark blue background
    frame[:] = (42, 23, 15)
    cv2.putText(frame, "ATTENDANCE SYSTEM CAMERA", (120, 180),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (244, 191, 251), 2)
    cv2.putText(frame, message, (140, 240),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    cv2.putText(frame, "Use Browser Webcam Mode or Check Camera Connection", (80, 300),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
    _, buf = cv2.imencode('.jpg', frame)
    return buf.tobytes()


def generate_attendance_stream(course_id, staff_db_id, mark_attendance_callback, students_map):
    """Stream for live face detection, course matching and marking attendance from server camera."""
    cap = open_webcam(0)
    if cap is None:
        err_bytes = create_error_frame("Server Webcam Unavailable")
        for _ in range(5):
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + err_bytes + b'\r\n')
        return

    session_marked = set()

    while True:
        ret, frame = cap.read()
        if not ret:
            err_bytes = create_error_frame("Camera Frame Read Error")
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + err_bytes + b'\r\n')
            break

        faces = detect_faces(frame)

        for (x, y, w, h) in faces:
            roi = extract_face_roi(frame, x, y, w, h)
            if roi is None:
                continue
            student_db_id, confidence = recognize_face(roi)

            if student_db_id is None:
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 0, 255), 2)
                cv2.putText(frame, "Unknown", (x, y-10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2)
                continue

            student = students_map.get(int(student_db_id))
            if student is None:
                continue

            # Check if enrolled in currently selected course
            if int(student['course_id']) != int(course_id):
                cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 165, 255), 2)
                cv2.putText(frame, f"{student['full_name']} - Wrong Course", (x, y-10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 165, 255), 2)
                continue

            color = (0, 200, 0)
            label = f"{student['full_name']} | {student['roll_number']}"

            if student_db_id not in session_marked:
                result = mark_attendance_callback(student_db_id, course_id, staff_db_id, confidence)
                if result == 'marked':
                    session_marked.add(student_db_id)
                    cv2.putText(frame, "MARKED PRESENT", (x, y + h + 20),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)
                elif result == 'duplicate':
                    session_marked.add(student_db_id)
                    color = (200, 200, 0)
                    cv2.putText(frame, "Already Marked", (x, y + h + 20),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 0), 2)
            else:
                cv2.putText(frame, "Present", (x, y + h + 20),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)

            cv2.rectangle(frame, (x, y), (x+w, y+h), color, 2)
            cv2.putText(frame, label, (x, y - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, color, 2)
            if confidence:
                cv2.putText(frame, f"Conf: {confidence:.1f}", (x, y - 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

        _, buf = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buf.tobytes() + b'\r\n')

    cap.release()


def generate_registration_stream(student_db_id, on_complete_callback):
    """Stream for capturing 50 samples and training student's LBPH model from server camera."""
    cap = open_webcam(0)
    if cap is None:
        err_bytes = create_error_frame("Server Webcam Unavailable")
        for _ in range(5):
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + err_bytes + b'\r\n')
        return

    samples = []
    count = 0
    total = FACE_SAMPLE_COUNT
    done = False

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        if not done:
            faces = detect_faces(frame)

            if len(faces) == 0:
                cv2.putText(frame, "No face - center your face", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)
            elif len(faces) > 1:
                cv2.putText(frame, "Multiple faces detected!", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)
            else:
                x, y, w, h = faces[0]
                roi = extract_face_roi(frame, x, y, w, h)
                if roi is not None:
                    samples.append(roi)
                    count += 1
                    cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 200, 0), 2)
                    cv2.putText(frame, f"Captured {count}/{total}", (x, y - 10),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 0), 2)

            bar_w = int((count / total) * frame.shape[1])
            cv2.rectangle(frame, (0, frame.shape[0]-10), (bar_w, frame.shape[0]), (0, 200, 0), -1)

            if count >= total:
                done = True
                recognizer = cv2.face.LBPHFaceRecognizer_create()
                labels_arr = [int(student_db_id)] * len(samples)
                recognizer.train(samples, np.array(labels_arr))
                model_path = os.path.join(FACE_MODELS_DIR, f"{student_db_id}.yml")
                recognizer.save(model_path)
                _load_recognizer(student_db_id, model_path)
                if on_complete_callback:
                    on_complete_callback(True, model_path, count)
                cv2.putText(frame, "Registration Complete!", (10, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)
        else:
            cv2.putText(frame, "Registration Complete! Close camera.", (10, 35),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 200, 0), 2)

        _, buf = cv2.imencode('.jpg', frame)
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buf.tobytes() + b'\r\n')

        if done:
            break

    cap.release()
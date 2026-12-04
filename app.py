from flask import Flask, render_template, request, redirect, url_for, session, send_from_directory
from flask_socketio import SocketIO, send, emit, join_room
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import os

app = Flask(__name__)
app.secret_key = "okul_sohbet_mukemmel_anahtar"
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///school_chat.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

UPLOAD_FOLDER = 'uploads'
ALLOWED_EXTENSIONS = {'pdf', 'png', 'jpg', 'jpeg'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

socketio = SocketIO(app)
db = SQLAlchemy(app)

active_users = {}

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='ogrenci')

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), nullable=False)
    text = db.Column(db.String(500), nullable=True)
    file_path = db.Column(db.String(200), nullable=True)
    room = db.Column(db.String(50), nullable=False)
    reactions = db.relationship('Reaction', backref='message', lazy=True, cascade="all, delete-orphan")

class PrivateMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender = db.Column(db.String(80), nullable=False)
    recipient = db.Column(db.String(80), nullable=False)
    text = db.Column(db.String(500), nullable=False)

class Reaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.Integer, db.ForeignKey('message.id'), nullable=False)
    username = db.Column(db.String(80), nullable=False)
    emoji = db.Column(db.String(10), nullable=False)

with app.app_context():
    db.create_all()

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

@app.route('/')
def index():
    if "user" in session:
        current_room = request.args.get('room', 'Genel')
        dm_target = request.args.get('dm', None)
        
        current_user = User.query.filter_by(username=session["user"]).first()
        user_role = current_user.role if current_user else 'ogrenci'
        
        messages = []
        if dm_target:
            messages = PrivateMessage.query.filter(
                ((PrivateMessage.sender == session["user"]) & (PrivateMessage.recipient == dm_target)) |
                ((PrivateMessage.sender == dm_target) & (PrivateMessage.recipient == session["user"]))
            ).all()
        else:
            messages = Message.query.filter_by(room=current_room).all()
            
        all_users = User.query.all()
        
        return render_template('index.html', 
                               user=session["user"], 
                               user_role=user_role, 
                               messages=messages, 
                               current_room=current_room,
                               dm_target=dm_target,
                               all_users=all_users)
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == "POST":
        username = request.form['username']
        password = request.form['password']
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            session["user"] = username
            return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == "POST":
        username = request.form['username']
        password = request.form['password']
        role = request.form.get('role', 'ogrenci')
        
        existing_user = User.query.filter_by(username=username).first()
        if not existing_user:
            hashed_password = generate_password_hash(password)
            new_user = User(username=username, password=hashed_password, role=role)
            db.session.add(new_user)
            db.session.commit()
            return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/logout')
def logout():
    session.pop("user", None)
    return redirect(url_for('login'))

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/delete/<int:msg_id>', methods=['POST'])
def delete_message(msg_id):
    if "user" in session:
        current_user = User.query.filter_by(username=session["user"]).first()
        if current_user and current_user.role == 'ogretmen':
            msg = Message.query.get(msg_id)
            if msg:
                room = msg.room
                db.session.delete(msg)
                db.session.commit()
                socketio.emit('message_deleted', {"id": msg_id}, room=room)
                return redirect(url_for('index', room=room))
    return redirect(url_for('index'))

@app.route('/upload', methods=['POST'])
def upload_file():
    if "user" not in session:
        return redirect(url_for('login'))
    
    room = request.form.get('room', 'Genel')
    sender = User.query.filter_by(username=session["user"]).first()

    if room == 'Duyurular' and sender and sender.role != 'ogretmen':
        return redirect(url_for('index', room=room))

    if 'file' in request.files:
        file = request.files['file']
        if file and file.filename != '' and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            
            new_msg = Message(username=session["user"], text="", file_path=filename, room=room)
            db.session.add(new_msg)
            db.session.commit()
            
            socketio.emit('message', {
                "id": new_msg.id,
                "user": session["user"], 
                "role": sender.role if sender else 'ogrenci',
                "text": "", 
                "file_path": filename, 
                "room": room
            }, room=room)
            
    return redirect(url_for('index', room=room))

@socketio.on('join')
def on_join(data):
    room = data['room']
    join_room(room)
    if "user" in session:
        active_users[request.sid] = session["user"]
        emit('update_users', list(set(active_users.values())), broadcast=True)

@socketio.on('disconnect')
def on_disconnect():
    if request.sid in active_users:
        del active_users[request.sid]
        emit('update_users', list(set(active_users.values())), broadcast=True)

@socketio.on('message')
def handle_message(data):
    if "user" in session:
        msg_text = data.get('text', '')
        room = data.get('room')
        recipient = data.get('recipient')
        
        sender = User.query.filter_by(username=session["user"]).first()
        if not sender:
            return

        if recipient:
            new_pm = PrivateMessage(sender=session["user"], recipient=recipient, text=msg_text)
            db.session.add(new_pm)
            db.session.commit()
            emit('private_message', {"sender": session["user"], "recipient": recipient, "text": msg_text})
        else:
            if room == 'Duyurular' and sender.role != 'ogretmen':
                return 
            
            new_msg = Message(username=session["user"], text=msg_text, file_path=None, room=room)
            db.session.add(new_msg)
            db.session.commit()
            
            send({
                "id": new_msg.id,
                "user": session["user"], 
                "role": sender.role,
                "text": msg_text, 
                "file_path": None, 
                "room": room
            }, room=room)

@socketio.on('add_reaction')
def handle_reaction(data):
    if "user" in session:
        message_id = data.get('message_id')
        emoji = data.get('emoji')
        room = data.get('room')
        
        existing = Reaction.query.filter_by(message_id=message_id, username=session["user"], emoji=emoji).first()
        if not existing:
            new_reaction = Reaction(message_id=message_id, username=session["user"], emoji=emoji)
            db.session.add(new_reaction)
            db.session.commit()
            
            socketio.emit('update_reaction', {
                "message_id": message_id,
                "username": session["user"],
                "emoji": emoji
            }, room=room)

if __name__ == '__main__':
    socketio.run(app, debug=True)

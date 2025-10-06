# Kredit by @Ardzoffc

import os
import logging
import time
import random
import json
import io
import zipfile
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.application import MIMEApplication
from datetime import datetime, timedelta, timezone
import asyncio
import sys 
from multiprocessing import Process 
import signal 
import ssl 

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes,
    ApplicationBuilder 
)
from telegram.error import BadRequest
from dotenv import load_dotenv
import phonenumbers
from phonenumbers import parse, format_number, PhoneNumberFormat
from pyfiglet import Figlet

# Setup logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# Muat variabel dari .env
load_dotenv()
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
# Pastikan OWNER_ID diubah ke integer
try:
    OWNER_ID = int(os.getenv("OWNER_ID", 0)) 
except ValueError:
    logger.error("OWNER_ID di .env harus berupa angka.")
    OWNER_ID = 0
    
TO_EMAIL_DEFAULT = os.getenv("TO_EMAIL", "android@support.whatsapp.com") 

# Token Verifikasi
VERIFIED_TOKEN_HASH = hash(TELEGRAM_TOKEN) if TELEGRAM_TOKEN else 0 

# =====================================================================
# === GLOBAL STATE & CONFIGURATION ====================================
# =====================================================================

# ID Foto yang sudah diunggah ke Telegram. Kosong saat bot pertama kali dijalankan.
PHOTO_ID = None
# GANTI URL INI DENGAN FOTO BOT ANDA!
DEFAULT_PHOTO_URL = "https://files.catbox.moe/g46vrw.jpg" 

FROM_EMAIL = [] 
APP_PASSWORD = [] 
TO_EMAIL_LIST = [TO_EMAIL_DEFAULT, "android@support.whatsapp.com"]
if TO_EMAIL_DEFAULT and TO_EMAIL_DEFAULT not in TO_EMAIL_LIST:
    TO_EMAIL_LIST.insert(0, TO_EMAIL_DEFAULT)

EMAIL_SUBJECT = "Question about WhatsApp for Android"
EMAIL_BODY = "Helo pihak WhatsApp, perkenalkan nama saya (Ardzz) saya ingin mengajukan banding tentang mendaftar nomor telefon, saat registrasi muncul teks (login tidak tersedia) mohon untuk memperbaiki masalah tersebut, nomor saya {nomor_telpon_lengkap}"
REVIEW_EMAIL_SUBJECT = "My WhatsApp Account Was Banned By Mistake"
REVIEW_EMAIL_BODY = "Kepada Tim WhatsApp, Saya percaya akun saya diblokir karena kesalahan. Saya mohon untuk meninjau kembali keputusan ini dan memulihkan akun saya segera. Nomor saya: {nomor_telpon_lengkap}"

CREDENTIALS_FILE = "credentials.json"
USER_CHATS = set() 
USER_STATE = {} 
LAST_REPORT_TIME = {} 
LAST_MESSAGE_TIME = {}
CLONE_BOTS = {} 
IS_MAIN_BOT = True 
USER_LIMITS = {} 
USER_CREDENTIALS = {} 

STATS = {
    'total_appeals': 0,
    'successful_appeals': 0,
    'failed_appeals': 0
}

STATE_TIMEOUT_SECONDS = 300 # 5 menit
MESSAGE_FLOOD_THRESHOLD = 1 # Hanya boleh 1 pesan per detik

# =====================================================================
# === UTILITY & PERSISTENCE FUNCTIONS =================================
# =====================================================================

def load_credentials():
    """Memuat semua kredensial dari file JSON."""
    global FROM_EMAIL, APP_PASSWORD, USER_CREDENTIALS
    if os.path.exists(CREDENTIALS_FILE):
        try:
            with open(CREDENTIALS_FILE, 'r') as f:
                data = json.load(f)
                # Kredensial Owner
                if data.get('owner_emails') and data.get('owner_passwords'):
                    FROM_EMAIL = data['owner_emails']
                    APP_PASSWORD = data['owner_passwords']
                # Kredensial Pengguna
                USER_CREDENTIALS = data.get('user_credentials', {})
                return {} 
        except Exception as e:
            logger.error(f"Gagal memuat kredensial: {e}")
            return {}
    return {}

def save_credentials(dummy_arg):
    """Menyimpan semua kredensial (Owner dan Pengguna) ke file JSON."""
    data_to_save = {
        'owner_emails': FROM_EMAIL,
        'owner_passwords': APP_PASSWORD,
        'user_credentials': USER_CREDENTIALS 
    }
    try:
        with open(CREDENTIALS_FILE, 'w') as f:
            json.dump(data_to_save, f, indent=4)
    except Exception as e:
        logger.error(f"Gagal menyimpan kredensial: {e}")

def print_figlet_banner(text):
    """Mencetak teks menggunakan font Figlet."""
    try:
        f = Figlet(font='slant') 
        print("="*60)
        print(f.renderText(text))
        print(f"[{'MAIN BOT' if IS_MAIN_BOT else 'CLONE BOT'}] - STATUS")
        print("="*60)
    except Exception:
        print(f"--- {text} ---")

def send_appeal_email(from_email, from_password, to_email, subject, body_html, zip_buffer, zip_filename):
    """Mengirim email banding menggunakan konteks SSL yang eksplisit."""
    context = ssl.create_default_context() 

    msg = MIMEMultipart()
    msg['From'] = from_email
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body_html, 'html'))
    part = MIMEApplication(zip_buffer.getvalue(), Name=zip_filename)
    part['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
    msg.attach(part)
    
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=context) as server:
            server.login(from_email, from_password)
            server.sendmail(from_email, to_email, msg.as_string())
            
    except (ssl.SSLError, smtplib.SMTPServerDisconnected):
        with smtplib.SMTP('smtp.gmail.com', 587) as server:
            server.ehlo()
            server.starttls(context=context) 
            server.ehlo()
            server.login(from_email, from_password)
            server.sendmail(from_email, to_email, msg.as_string())


def create_whatsapp_report(phone_number_obj, formatted_number):
    """Membuat objek data laporan WhatsApp (JSON) dan mengemasnya dalam ZIP."""
    JDT = timezone(timedelta(hours=7)) 
    now = datetime.now(JDT)
    iso_time = now.strftime('%Y-%m-%d %H:%M:%S.000+0700') 
    report_data = {
            "App": "com.whatsapp",
            "Architecture": "armv8l",
            "AutoConf status": "autoconf_server_enabled",
            "Board": "dandelion",
            "Build": "Redmi/dandelion_id/dandelion:11/RP1A.200720.011/V12.5.4.0.RCDIDXM:user/release-keys",
           "CCode": f"{phone_number_obj.country_code} {phone_number_obj.national_number}",
            "CPU ABI": "armeabi-v7a",
            "Carrier": "XL",
            "Description": "2.25.26.74",
            "Device": "dandelion",
            "Device ID": 0,
            "Device ISO8601": iso_time,
            "Email OTP status": "email_otp_not_eligible",
            "Embeddings Index": "state: NOT_STARTED, progress: 0, finished: --, last updated: --",
            "FAQ Results Read": 10,
            "FAQ Results Returned": 10,
            "Is Foldable": False,
            "Is Tablet": False,
            "Kernel": "Unknown release unknown version",
            "LC": "",
            "LG": "pl",
            "Manufacturer": "Xiaomi",
            "Missing Permissions": "android.permission.BLUETOOTH_CONNECT, android.permission.POST_NOTIFICATIONS, android.permission.CAMERA, android.permission.RECORD_AUDIO, android.permission.READ_EXTERNAL_STORAGE, android.permission.RECEIVE_SMS, android.permission.FOREGROUND_SERVICE_DATA_SYNC, android.permission.ACCESS_COARSE_LOCATION, android.permission.ACCESS_FINE_LOCATION, android.permission.ACCESS_MEDIA_LOCATION, android.permission.FOREGROUND_SERVICE_LOCATION, android.permission.INSTALL_SHORTCUT, android.permission.READ_CONTACTS, android.permission.READ_BASIC_PHONE_STATE, android.permission.SCHEDULE_EXACT_ALARM, android.permission.SEND_SMS, android.permission.WRITE_CONTACTS, android.permission.WRITE_EXTERNAL_STORAGE, android.permission.READ_MEDIA_AUDIO, android.permission.READ_MEDIA_IMAGES, android.permission.READ_MEDIA_VIDEO, android.permission.READ_MEDIA_VISUAL_USER_SELECTED, android.permission.REQUEST_INSTALL_PACKAGES, com.sec.android.provider.badge.permission.READ, com.sec.android.provider.badge.permission.WRITE, com.htc.launcher.permission.READ_SETTINGS, com.htc.launcher.permission.UPDATE_SHORTCUT, com.sonyericsson.home.permission.BROADCAST_BADGE, com.sonymobile.home.permission.PROVIDER_INSERT_BADGE, com.huawei.android.launcher.permission.READ_SETTINGS, com.huawei.android.launcher.permission.WRITE_SETTINGS, com.huawei.android.launcher.permission.CHANGE_BADGE, android.permission.CALL_PHONE, android.permission.GET_ACCOUNTS, android.permission.FOREGROUND_SERVICE_MICROPHONE, android.permission.FOREGROUND_SERVICE_CAMERA, android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION, android.permission.FOREGROUND_SERVICE_PHONE_CALL, android.permission.NEARBY_WIFI_DEVICES, android.permission.DETECT_SCREEN_CAPTURE, android.permission.BLUETOOTH_SCAN, android.permission.BLUETOOTH_ADVERTISE, android.permission.RUN_USER_INITIATED_JOBS",
            "Model": "M2006C3LG",
            "Network Type": "L.T.E.",
            "OS": "11",
            "PSI abprops:": "ai_psi_enabled:false, semantic_search_enabled:false",
            "Phone Type": "G.S.M.",
            "Product": "dandelion_id",
            "Radio MCC-MNC": "510-11",
            "SIM MCC-MNC": "510-11",
            "Target": "release",
            "Version": "2.25.26.74",
            "WA old status": "wa_old_entered",
            "Debug info": "unregistered",
            "MDEnabled": True,
            "HasMdCompanion": False,
            "Context": "deeplink/support",
            "useragent": "WhatsApp/2.25.26.74 Android/11 Device/Xiaomi-M2006C3LG",
            "Socket Conn": "DN",
            "Free Space Built-In": "713191424 (713 MB)",
            "Free Space Removable": "713191424 (713 MB)",
            "Smb count": "0",
            "Ent count": "0",
            "Connection": "M.O.B.I.L.E. (L.T.E.)",
            "Diagnostic Codes": "FE-GDE FE-GDC FE-VIDC FE-SMSRTV ",
            "Sim": " 5",
            "L Distance": 9,
            "Network metered": "449:true",
            "Network restricted": "449:false",
            "Data roaming": "false",
            "Tel roaming": "false",
            "ABprops hash state": "unregistered",
            "Serverprops hash state": "unregistered",
            "anid": "80785e3c-2660-4cc4-85cf-4f30dc49d2d0",
            "XPMigrated": "no",
            "Screen reader": False,
            "Fingerprint eligible": False,
            "Last local backup time": "never",
            "Google account added": False,
            "Groups media visibility": "default",
            "Individual media visibility": "default",
            "In scoped mode": True,
            "Has unexpected .nomedia": False,
            "Is Companion": False,
            "Has Wear OS Companion": False,
            "saga_copy": "true",
            "pn": "".join(filter(str.isdigit, formatted_number)),
    }
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        json_content = json.dumps(report_data, indent=4).encode('utf-8')
        zf.writestr("banding.json", json_content)
    zip_buffer.seek(0)
    return zip_buffer

async def edit_or_send_message(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int, text: str, reply_markup: InlineKeyboardMarkup):
    """Mengedit pesan yang berisi FOTO + CAPTION + BUTTONS."""
    global PHOTO_ID
    
    try:
        # Coba edit pesan yang ada (menggunakan InputMediaPhoto)
        media = InputMediaPhoto(media=PHOTO_ID or DEFAULT_PHOTO_URL, caption=text, parse_mode='HTML')
        await context.bot.edit_message_media(
            chat_id=chat_id,
            message_id=message_id,
            media=media,
            reply_markup=reply_markup
        )
    except BadRequest as e:
        error_message = str(e)
        if "Message is not modified" in error_message:
            return 
        elif "message to edit not found" in error_message or "message is not a photo" in error_message or "message to edit not found" in error_message or "There is no text in the message to edit" in error_message:
            # Fallback jika gagal mengedit media (misal: pesan lama hanya teks atau tidak ditemukan)
            try:
                # Coba edit sebagai pesan teks jika gagal edit media
                await context.bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id, reply_markup=reply_markup, parse_mode='HTML')
            except BadRequest as inner_e:
                if "Message is not modified" in str(inner_e):
                    return
                logger.warning(f"Gagal mengedit pesan (Inner Fallback): {inner_e}. Mengirim pesan baru.")
                # Kirim pesan baru sebagai fallback akhir
                await context.bot.send_photo(chat_id, PHOTO_ID or DEFAULT_PHOTO_URL, caption=text, reply_markup=reply_markup, parse_mode='HTML')
            except Exception as inner_e:
                logger.error(f"Gagal mengedit pesan (Inner Fallback Critical): {inner_e}")
                await context.bot.send_photo(chat_id, PHOTO_ID or DEFAULT_PHOTO_URL, caption=text, reply_markup=reply_markup, parse_mode='HTML')
        else:
            logger.error(f"Gagal mengedit pesan (Original BadRequest): {e}")
            await context.bot.send_message(chat_id, "❌ Terjadi kesalahan saat memperbarui menu. Silakan coba /start lagi.", parse_mode='HTML')
    except Exception as e:
        logger.error(f"Gagal mengedit pesan (Critical): {e}")
        # Kirim pesan baru sebagai fallback jika ada error kritis
        await context.bot.send_photo(chat_id, PHOTO_ID or DEFAULT_PHOTO_URL, caption=text, reply_markup=reply_markup, parse_mode='HTML')

async def clear_expired_states_job(context: ContextTypes.DEFAULT_TYPE):
    """Menghapus state pengguna yang sudah lama (idle) untuk keamanan."""
    current_time = time.time()
    
    keys_to_delete = [
        chat_id for chat_id, state in USER_STATE.items() 
        if 'timestamp' in state and (current_time - state['timestamp']) > STATE_TIMEOUT_SECONDS
    ]
    
    for chat_id in keys_to_delete:
        USER_STATE.pop(chat_id, None)
        logger.info(f"State pengguna {chat_id} dihapus karena idle.")

    last_report_keys = [
        chat_id for chat_id, last_time in LAST_REPORT_TIME.items() 
        if (current_time - last_time) > STATE_TIMEOUT_SECONDS * 2
    ]
    for chat_id in last_report_keys:
        LAST_REPORT_TIME.pop(chat_id, None)
        
    last_message_keys = [
        chat_id for chat_id, last_time in LAST_MESSAGE_TIME.items()
        if (current_time - last_time) > 300
    ]
    for chat_id in last_message_keys:
        LAST_MESSAGE_TIME.pop(chat_id, None)

def run_bot(token: str, is_main: bool):
    """Fungsi pembantu untuk menginisialisasi dan menjalankan bot."""
    global IS_MAIN_BOT
    IS_MAIN_BOT = is_main
    
    if is_main and hash(token) != VERIFIED_TOKEN_HASH:
        logger.error("❌ Token UTAMA yang dijalankan tidak sesuai dengan VERIFIED_TOKEN_HASH. Skrip dihentikan.")
        return 

    application = Application.builder().token(token).build()
    
    # Pendaftaran Handlers
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("broadcast", broadcast_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("addlimit", addlimit_command)) 
    application.add_handler(CommandHandler("dellimit", dellimit_command)) 
    application.add_handler(CommandHandler("id", check_user_id_command)) # <--- Perintah Cek ID Universal
    
    # Handle semua pesan teks non-command.
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    # Pendaftaran Handler Callback
    application.add_handler(CallbackQueryHandler(start_command, pattern='^main_menu_cb$'))
    application.add_handler(CallbackQueryHandler(handle_callback_query))

    if IS_MAIN_BOT:
        application.job_queue.run_repeating(clear_expired_states_job, interval=60, first=5)
        
    logger.info(f"Bot {'UTAMA' if IS_MAIN_BOT else 'CLONE'} dimulai...")
    # Menggunakan run_polling untuk memastikan bot mengambil update dari Telegram
    application.run_polling(allowed_updates=Update.ALL_TYPES, stop_signals=[signal.SIGINT, signal.SIGTERM])
    logger.info(f"Bot {'UTAMA' if IS_MAIN_BOT else 'CLONE'} berhenti.")
    
# =====================================================================
# === CORE BANDING LOGIC ==============================================
# =====================================================================

async def execute_banding(update: Update, context: ContextTypes.DEFAULT_TYPE, phone_number: str, is_review: bool):
    """Fungsi pembantu untuk mengeksekusi proses pengiriman email banding (Fix Merah atau Tinjau)."""
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    # NILAI TETAP 1 SESUAI PERMINTAAN
    limit_cost = 1 
    
    # 1. Tampilkan Notifikasi Loading (Loading Replay)
    loading_message = await context.bot.send_message(chat_id, "⏳ Memproses Banding... Harap tunggu. Proses ini memerlukan waktu 5-15 detik untuk menyiapkan data dan mengirim email.", parse_mode='HTML')
    loading_message_id = loading_message.message_id
    
    current_limit = USER_LIMITS.get(chat_id, 0)
    
    # 2. Pengecekan Limit (Owner UNLIMITED)
    if user_id != OWNER_ID:
        if current_limit < limit_cost:
            USER_STATE.pop(chat_id, None)
            try: await context.bot.delete_message(chat_id, loading_message_id) 
            except Exception: pass
            return await context.bot.send_message(chat_id, "❌ Limit banding Anda sudah habis. Silakan beli dan tambah limit Anda melalui menu utama.")
    
    last_time = LAST_REPORT_TIME.get(chat_id, 0)
    if (time.time() - last_time) < 60: 
        USER_STATE.pop(chat_id, None)
        try: await context.bot.delete_message(chat_id, loading_message_id)
        except Exception: pass
        return await context.bot.send_message(chat_id, "⚠️ Anda terlalu cepat! Mohon tunggu 60 detik sebelum mengirim banding lagi.")
    
    state = USER_STATE.get(chat_id, {})
    
    if is_review:
        selected_subject = state.get('selected_subject', REVIEW_EMAIL_SUBJECT)
        selected_body = state.get('selected_body', REVIEW_EMAIL_BODY)
        selected_to_email = state.get('selected_to_email', TO_EMAIL_LIST[0])
    else:
        # LOGIKA FIX MERAH
        selected_subject = EMAIL_SUBJECT
        selected_body = EMAIL_BODY
        selected_to_email = TO_EMAIL_LIST[0]
        
    STATS['total_appeals'] += 1
    selected_from_email = ''
    try:
        phone_number_obj = phonenumbers.parse(phone_number, "ID") 
        if not phonenumbers.is_valid_number(phone_number_obj): raise ValueError("Nomor tidak valid")
        formatted_number = phonenumbers.format_number(phone_number_obj, PhoneNumberFormat.INTERNATIONAL)
        
        # Buat ZIP data untuk Fix Merah
        zip_buffer = create_whatsapp_report(phone_number_obj, formatted_number) 
        zip_filename = 'banding.zip' 
        
        # --- LOGIKA POOL EMAIL (GABUNGAN OWNER DAN PENGGUNA) ---
        email_pool = []
        
        # Tambahkan email Owner
        for i in range(len(FROM_EMAIL)):
             email_pool.append({'email': FROM_EMAIL[i], 'password': APP_PASSWORD[i]})
        
        # Tambahkan email Pengguna yang terdaftar
        user_creds_list = [
            cred for creds in USER_CREDENTIALS.values() for cred in creds
        ]
        email_pool.extend(user_creds_list)
        
        if not email_pool: raise Exception("Tidak ada email bot terdaftar untuk mengirim banding.")
        
        selected_cred = random.choice(email_pool)
        selected_from_email = selected_cred['email']
        selected_password = selected_cred['password']
        # --------------------------------------------
        
        email_body_final = selected_body.replace('{nomor_telpon_lengkap}', formatted_number)
        email_body_html = email_body_final.replace('\n', '<br>')
        
        send_appeal_email(selected_from_email, selected_password, selected_to_email, selected_subject, 
                          email_body_html, zip_buffer, zip_filename)
        
        # Kurangi Limit HANYA jika BUKAN Owner
        if user_id != OWNER_ID:
            USER_LIMITS[chat_id] = current_limit - limit_cost 
        
        LAST_REPORT_TIME[chat_id] = time.time()
        STATS['successful_appeals'] += 1
        
        limit_status = f"Sisa limit Anda: <b>{USER_LIMITS[chat_id]}</b>" if user_id != OWNER_ID else "Status limit: <b>Owner (Unlimited)</b>"

        # Hapus pesan loading sebelum mengirim pesan sukses
        try: await context.bot.delete_message(chat_id, loading_message_id) 
        except Exception: pass
        
        await context.bot.send_message(
            chat_id,
            f"✅ Fix Merah Berhasil Dikirim!\n"
            f"Nomor: <code>{formatted_number}</code>\n"
            f"Dari Email: <code>{selected_from_email}</code>\n"
            f"Ke Email: <code>{selected_to_email}</code>\n"
            f"Status Lampiran: Data Terlampir\n"
            f"{limit_status}\n"
            f"💌 PESAN: TUNGGU 1-2 MENIT SEBELUM VERIFIKASI KEMBALI, JIKA NOMOR MASIH MERAH BERARTI EMAIL SEDANG LIMIT🥵\n",
            parse_mode='HTML'
        )
        USER_STATE.pop(chat_id, None)
        
    except ValueError as e:
        STATS['failed_appeals'] += 1
        # Hapus pesan loading sebelum mengirim pesan gagal
        try: await context.bot.delete_message(chat_id, loading_message_id)
        except Exception: pass
        await context.bot.send_message(chat_id, f"❌ Format nomor telepon tidak valid atau terjadi kesalahan: {e}. Pastikan nomor benar (+628...).")
        USER_STATE.pop(chat_id, None)
    except Exception as e:
        # Kurangi limit bahkan jika error pengiriman (HANYA jika BUKAN Owner)
        if user_id != OWNER_ID:
            USER_LIMITS[chat_id] = current_limit - limit_cost 
            limit_status = f"Sisa limit Anda: <b>{USER_LIMITS[chat_id]}</b>"
        else:
            limit_status = "Status limit: <b>Owner (Unlimited)</b>"
            
        STATS['failed_appeals'] += 1
        error_message = f"❌ Gagal mengirim: Kesalahan Autentikasi atau SMTP pada <code>{selected_from_email}</code>." if 'authentication failed' in str(e) else f"❌ Terjadi kesalahan saat mengirim: {str(e)}"
        
        # Hapus pesan loading sebelum mengirim pesan gagal
        try: await context.bot.delete_message(chat_id, loading_message_id)
        except Exception: pass
        
        await context.bot.send_message(chat_id, error_message + f"\n{limit_status}", parse_mode='HTML')
        USER_STATE.pop(chat_id, None)

# =====================================================================
# === UTILITY KHUSUS OWNER EMAIL (BARU) ===============================
# =====================================================================

def get_owner_emails_list():
    """Mengembalikan daftar email owner dengan indeks."""
    email_list = []
    for i, email in enumerate(FROM_EMAIL):
        email_list.append((i, email))
    return email_list

# =====================================================================
# === HANDLER MESSAGE (State Machine) =================================
# =====================================================================

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menangani pesan teks berdasarkan state pengguna."""
    global EMAIL_SUBJECT, EMAIL_BODY, REVIEW_EMAIL_SUBJECT, REVIEW_EMAIL_BODY, TO_EMAIL_LIST, FROM_EMAIL, APP_PASSWORD, USER_CREDENTIALS
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    text = update.message.text
    state = USER_STATE.get(chat_id)

    # --- LOGGING DEBUGGING PENERIMAAN PESAN ---
    logger.info(f"Pesan diterima dari {chat_id}. Teks: '{text[:20]}...'. State: {state}")
    # ------------------------------------------

    current_time = time.time()
    last_msg_time = LAST_MESSAGE_TIME.get(chat_id, 0)
    if (current_time - last_msg_time) < MESSAGE_FLOOD_THRESHOLD:
        LAST_MESSAGE_TIME[chat_id] = current_time 
        return logger.warning(f"Flood: Pengguna {chat_id} mengirim pesan terlalu cepat.")
    LAST_MESSAGE_TIME[chat_id] = current_time
    
    if not state or text.startswith('/'): 
        # Jika bukan dalam state dan bukan command, abaikan atau berikan pesan default.
        if not text.startswith('/'):
            # Kirim pesan dengan keyboard utama jika tidak dalam state dan bukan command
            # Pastikan fungsi dipanggil dengan user_id
            await context.bot.send_message(chat_id, "Silakan gunakan menu di bawah atau ketik /start untuk kembali ke menu utama.", 
                                            reply_markup=get_main_menu_keyboard(user_id))
        return

    step = state.get('step')
    USER_STATE[chat_id]['timestamp'] = current_time

    # --- Banding Fix Merah ---
    if step == 'waiting_for_number_fix_merah':
        await execute_banding(update, context, text, is_review=False)

    # --- State Pendaftaran Email Pengguna untuk Limit ---
    elif step == 'waiting_for_user_email':
        email = text.strip()
        if '@' not in email or '.' not in email:
            USER_STATE.pop(chat_id, None)
            return await update.message.reply_text("❌ Format email tidak valid. Silakan ulangi /start dan coba lagi.")
            
        USER_STATE[chat_id]['email'] = email
        USER_STATE[chat_id]['step'] = 'waiting_for_user_password'
        await update.message.reply_text("Sekarang, silakan masukkan App Password Gmail Anda (BUKAN password utama).\n\nJika Anda tidak tahu cara mendapatkannya, gunakan tombol Bantuan App Password di menu Tambah Limit.")

    elif step == 'waiting_for_user_password':
        password = text.strip()
        user_email = state['email']
        
        # Tambahkan pesan loading untuk verifikasi
        verif_msg = await update.message.reply_text("⏳ Memverifikasi kredensial... Mohon tunggu sebentar.")
        
        try:
            # 1. Verifikasi Kredensial dengan mencoba login ke server SMTP
            context_ssl = ssl.create_default_context()
            
            try:
                with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=context_ssl) as server:
                    server.login(user_email, password)
            except (ssl.SSLError, smtplib.SMTPServerDisconnected):
                 # Fallback ke SMTP (Port 587) + STARTTLS
                with smtplib.SMTP('smtp.gmail.com', 587) as server:
                    server.ehlo()
                    server.starttls(context=context_ssl)
                    server.ehlo()
                    server.login(user_email, password)
            
            # --- JIKA VERIFIKASI BERHASIL ---
            
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            
            # 2. Simpan Kredensial Pengguna ke Database Bot
            if chat_id not in USER_CREDENTIALS:
                USER_CREDENTIALS[chat_id] = []
                
            if any(item.get('email') == user_email for item in USER_CREDENTIALS.get(chat_id, [])):
                await update.message.reply_text("⚠️ Email ini sudah terdaftar di akun Anda.")
                USER_STATE.pop(chat_id, None)
                return
                
            USER_CREDENTIALS[chat_id].append({'email': user_email, 'password': password})
            
            # 3. Tambahkan Limit (+5)
            current_limit = USER_LIMITS.get(chat_id, 0)
            USER_LIMITS[chat_id] = current_limit + 5 
            
            # 4. Simpan ke file (Persistensi)
            save_credentials({}) 
            
            await update.message.reply_text(
                f"🎉 Verifikasi Sukses! Email <code>{user_email}</code> berhasil ditambahkan ke database bot.\n"
                f"Anda mendapatkan <b>+5 Limit Banding</b>. Total Limit Anda sekarang: <b>{USER_LIMITS[chat_id]}</b>.",
                parse_mode='HTML'
            )
            
        except smtplib.SMTPAuthenticationError:
            # Penolakan tegas untuk error autentikasi
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            await update.message.reply_text(
                "❌ Verifikasi Gagal: Kredensial Ditolak!\n"
                "Email atau App Password Anda salah. Pastikan App Password yang dimasukkan sudah benar dan Verifikasi 2 Langkah Gmail sudah aktif.", 
                parse_mode='HTML'
            )
        except Exception as e:
            # Penolakan tegas untuk error lain (Koneksi, dll.)
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            await update.message.reply_text(
                f"❌ Verifikasi Gagal: Kesalahan Koneksi/Lainnya!\n"
                f"Terjadi masalah saat mencoba menyambungkan ke Gmail. Coba pastikan email bisa mengirimkan pesan atau ulangi lagi. Error detail: {str(e)}", 
                parse_mode='HTML'
            )

        USER_STATE.pop(chat_id, None)

    # --- State Pendaftaran Email Owner ---
    elif step == 'waiting_for_owner_email':
        if user_id != OWNER_ID:
            USER_STATE.pop(chat_id, None)
            return await update.message.reply_text("❌ Akses Ditolak.")
        
        email = text.strip()
        if '@' not in email or '.' not in email:
            USER_STATE.pop(chat_id, None)
            return await update.message.reply_text("❌ Format email tidak valid. Silakan ulangi /start dan coba lagi.")
            
        USER_STATE[chat_id]['owner_email'] = email
        USER_STATE[chat_id]['step'] = 'waiting_for_owner_password'
        await update.message.reply_text("Masukkan App Password Gmail untuk email Owner ini.")

    elif step == 'waiting_for_owner_password':
        if user_id != OWNER_ID:
            USER_STATE.pop(chat_id, None)
            return await update.message.reply_text("❌ Akses Ditolak.")
            
        password = text.strip()
        owner_email = state['owner_email']
        
        verif_msg = await update.message.reply_text("⏳ Memverifikasi kredensial Owner... Mohon tunggu sebentar.")
        
        try:
            # Lakukan Verifikasi Kredensial (Sama seperti user)
            context_ssl = ssl.create_default_context()
            
            try:
                with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=context_ssl) as server:
                    server.login(owner_email, password)
            except (ssl.SSLError, smtplib.SMTPServerDisconnected):
                with smtplib.SMTP('smtp.gmail.com', 587) as server:
                    server.ehlo()
                    server.starttls(context=context_ssl)
                    server.ehlo()
                    server.login(owner_email, password)
            
            # --- JIKA VERIFIKASI BERHASIL ---
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            
            if owner_email in FROM_EMAIL:
                await update.message.reply_text("⚠️ Email ini sudah terdaftar sebagai email Owner.")
                
            else:
                # Simpan Kredensial Owner
                FROM_EMAIL.append(owner_email)
                APP_PASSWORD.append(password)
                save_credentials({}) 
                
                await update.message.reply_text(
                    f"🎉 Verifikasi Sukses! Email Owner <code>{owner_email}</code> berhasil ditambahkan sebagai email prioritas bot.",
                    parse_mode='HTML'
                )
                
        except smtplib.SMTPAuthenticationError:
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            await update.message.reply_text(
                "❌ Verifikasi Gagal: Kredensial Owner Ditolak!\n"
                "Pastikan App Password sudah benar.", 
                parse_mode='HTML'
            )
        except Exception as e:
            await context.bot.delete_message(chat_id, verif_msg.message_id)
            await update.message.reply_text(
                f"❌ Verifikasi Gagal: Kesalahan Koneksi/Lainnya! Error: {str(e)}", 
                parse_mode='HTML'
            )

        USER_STATE.pop(chat_id, None)

# =====================================================================
# === HANDLER COMMANDS & KEYBOARD GENERATOR ===========================
# =====================================================================

def get_main_menu_keyboard(user_id):
    """Membuat keyboard menu utama dengan status limit."""
    # user_id sudah diterima sebagai argumen, tidak perlu diinisialisasi ulang
    current_limit = USER_LIMITS.get(user_id, 0)
    
    # OWNER memiliki limit unlimited
    limit_status = f"Limit: {current_limit}"
    if user_id == OWNER_ID:
        limit_status = "Limit: Owner (Unlimited)"

    keyboard = [
        [InlineKeyboardButton("Banding WhatsApp", callback_data='banding_menu_cb')],
        [InlineKeyboardButton(f"➕ {limit_status}", callback_data='increase_limit_cb')],
        [InlineKeyboardButton("🆔 Cek ID Saya", callback_data=f'my_id_cb_{user_id}')], # user_id sudah didefinisikan di sini
        # Tombol untuk Owner
        *([
            [InlineKeyboardButton("⚙️ Menu Owner", callback_data='owner_menu_cb')]
        ] if user_id == OWNER_ID else [])
    ]
    return InlineKeyboardMarkup(keyboard)

async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menangani perintah /start dan callback main_menu_cb, termasuk pengiriman foto."""
    global PHOTO_ID
    
    if update.callback_query:
        query = update.callback_query
        chat_id = query.message.chat.id
        message_id = query.message.message_id
        await query.answer()
        # Jika dari callback, kita tidak perlu mengirim foto baru, hanya edit
    else:
        chat_id = update.effective_chat.id
        # Hapus pesan /start untuk tampilan yang lebih bersih jika dimungkinkan
        try: await update.effective_message.delete()
        except BadRequest: pass 
        
    user_id = update.effective_user.id # Dapatkan user_id di sini

    USER_STATE.pop(chat_id, None) 
    
    # --- LOGIKA PENAMBAHAN LIMIT UNTUK PENGGUNA BARU ---
    # Jika user_id TIDAK ada di USER_LIMITS DAN BUKAN Owner, berikan 5 limit awal
    if user_id not in USER_LIMITS and user_id != OWNER_ID:
        USER_LIMITS[user_id] = 5  # <--- MEMBERI 5 LIMIT AWAL
        logger.info(f"Pengguna baru {user_id} diberi 5 limit awal.")
    # --------------------------------------------------
        
    USER_CHATS.add(chat_id)

    welcome_text = (
        f"Halo! Saya Bot Banding WhatsApp milik Owner @ArdzzOfficial.\n\n"
        f"Gunakan menu di bawah untuk mulai mengirim Banding Fix Merah atau untuk menambah limit Anda."
    )
    
    keyboard = get_main_menu_keyboard(user_id) # Panggil fungsi dengan user_id
    
    # Logic untuk mengirim atau mengedit pesan
    if update.callback_query:
        # Jika dari callback, edit pesan media yang ada
        await edit_or_send_message(context, chat_id, message_id, welcome_text, keyboard)
    else:
        # Jika dari /start, kirim foto baru.
        sent_message = await context.bot.send_photo(
            chat_id, 
            photo=PHOTO_ID or DEFAULT_PHOTO_URL, # Gunakan ID jika ada, jika tidak, gunakan URL
            caption=welcome_text, 
            reply_markup=keyboard, 
            parse_mode='HTML'
        )
        # Jika kita menggunakan URL untuk mengirim, simpan file_id-nya untuk penggunaan berikutnya
        if not PHOTO_ID and sent_message.photo:
            PHOTO_ID = sent_message.photo[-1].file_id

async def check_user_id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    [PERBAIKAN] Menampilkan ID pengguna sendiri atau ID pengguna lain (melalui reply) sebagai balasan teks minimalis.
    Dapat digunakan oleh SEMUA pengguna.
    """
    
    # Tentukan target pengguna
    if update.message.reply_to_message:
        target_user_id = update.message.reply_to_message.from_user.id
    else:
        target_user_id = update.effective_user.id
        
    # Kirim ID numerik saja. Gunakan code block (<code>) agar mudah disalin.
    await update.message.reply_text(
        f"<code>{target_user_id}</code>",
        parse_mode='HTML' 
    )


async def addlimit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menambahkan limit banding ke pengguna tertentu (Khusus Owner)."""
    chat_id = update.effective_chat.id
    if chat_id != OWNER_ID: return await update.message.reply_text("❌ Perintah ini <b>hanya untuk Owner</b> bot.", parse_mode='HTML')
    
    if len(context.args) != 2:
        return await update.message.reply_text("Penggunaan: <code>/addlimit [ID_User] [Jumlah]</code>\nContoh: <code>/addlimit 123456789 10</code>", parse_mode='HTML')

    try:
        target_id = int(context.args[0])
        amount = int(context.args[1])
        if amount <= 0: raise ValueError("Jumlah harus positif.")
        
        # Inisialisasi limit jika belum ada
        if target_id not in USER_LIMITS:
            USER_LIMITS[target_id] = 0
            
        USER_LIMITS[target_id] += amount
        
        await update.message.reply_text(
            f"✅ Berhasil! Ditambahkan <b>+{amount} Limit</b> ke User ID <code>{target_id}</code>.\nTotal limit user tersebut: <b>{USER_LIMITS[target_id]}</b>", 
            parse_mode='HTML'
        )
        
        # Kirim notifikasi sukses ke target ID
        try:
            await context.bot.send_message(
                target_id, 
                f"🎉 Limit Anda bertambah <b>+{amount}</b> oleh Owner!\n"
                f"Ini adalah balasan atas pembelian/permintaan Anda.\n"
                f"Total Limit Anda sekarang: <b>{USER_LIMITS[target_id]}</b>", 
                parse_mode='HTML'
            )
        except Exception:
            logger.warning(f"Gagal mengirim notifikasi limit ke user {target_id}. Mungkin user memblokir bot.")
            
    except ValueError:
        await update.message.reply_text("❌ ID User atau Jumlah harus berupa angka yang valid.", parse_mode='HTML')
    except Exception as e:
        await update.message.reply_text(f"❌ Terjadi kesalahan: {e}", parse_mode='HTML')

async def dellimit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mengurangi limit banding ke pengguna tertentu (Khusus Owner)."""
    chat_id = update.effective_chat.id
    if chat_id != OWNER_ID: return await update.message.reply_text("❌ Perintah ini <b>hanya untuk Owner</b> bot.", parse_mode='HTML')
    
    if len(context.args) != 2:
        return await update.message.reply_text("Penggunaan: <code>/dellimit [ID_User] [Jumlah]</code>\nContoh: <code>/dellimit 123456789 10</code>", parse_mode='HTML')

    try:
        target_id = int(context.args[0])
        amount = int(context.args[1])
        if amount <= 0: raise ValueError("Jumlah harus positif.")
        
        if target_id not in USER_LIMITS:
            return await update.message.reply_text(f"⚠️ User ID <code>{target_id}</code> tidak memiliki limit yang tercatat.", parse_mode='HTML')
            
        USER_LIMITS[target_id] = max(0, USER_LIMITS[target_id] - amount) # Pastikan limit tidak negatif
        
        await update.message.reply_text(
            f"✅ Berhasil! Dikurangi <b>-{amount} Limit</b> dari User ID <code>{target_id}</code>.\nTotal limit user tersebut: <b>{USER_LIMITS[target_id]}</b>", 
            parse_mode='HTML'
        )
        
    except ValueError:
        await update.message.reply_text("❌ ID User atau Jumlah harus berupa angka yang valid.", parse_mode='HTML')
    except Exception as e:
        await update.message.reply_text(f"❌ Terjadi kesalahan: {e}", parse_mode='HTML')


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menangani perintah /broadcast (Khusus Owner)."""
    chat_id = update.effective_chat.id
    if chat_id != OWNER_ID: return await update.message.reply_text("❌ Perintah ini <b>hanya untuk Owner</b> bot.", parse_mode='HTML')
    
    message = update.message.text.partition(' ')[2]
    if not message:
        return await update.message.reply_text("Penggunaan: <code>/broadcast [Pesan]</code>", parse_mode='HTML')

    sent_count = 0
    failed_count = 0
    
    # Gunakan USER_CHATS untuk broadcast
    target_chats = list(USER_CHATS)
    await update.message.reply_text(f"⏳ Memulai broadcast ke {len(target_chats)} chat...")

    for target_chat_id in target_chats:
        try:
            await context.bot.send_message(target_chat_id, message, parse_mode='HTML')
            sent_count += 1
            await asyncio.sleep(0.05) 
        except Exception as e:
            failed_count += 1
            logger.warning(f"Gagal mengirim broadcast ke {target_chat_id}: {e}")

    await update.message.reply_text(
        f"✅ Broadcast Selesai!\n"
        f"Berhasil terkirim: {sent_count}\n"
        f"Gagal terkirim: {failed_count}",
        parse_mode='HTML'
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menampilkan statistik bot (Khusus Owner)."""
    chat_id = update.effective_chat.id
    if chat_id != OWNER_ID: 
        if update.callback_query: 
            return 
        else:
            return await update.message.reply_text("❌ Perintah ini <b>hanya untuk Owner</b> bot.", parse_mode='HTML')

    total_users = len(USER_CHATS)
    total_emails = len(FROM_EMAIL) + sum(len(creds) for creds in USER_CREDENTIALS.values())
    
    stats_text = (
        "📊 STATISTIK BOT\n\n"
        f"👤 Total Pengguna Aktif: <b>{total_users}</b>\n"
        f"📧 Total Email Bot (Owner + User): <b>{total_emails}</b>\n\n"
        f"--- STATUS BANDING ---\n"
        f"➡️ Total Banding Terkirim: <b>{STATS['total_appeals']}</b>\n"
        f"✅ Banding Sukses: <b>{STATS['successful_appeals']}</b>\n"
        f"❌ Banding Gagal: <b>{STATS['failed_appeals']}</b>"
    )

    # Jika dipanggil dari tombol stats, edit pesan foto.
    if update.callback_query:
        query = update.callback_query
        message_id = query.message.message_id
        keyboard = [[InlineKeyboardButton("⬅️ Menu Owner", callback_data='owner_menu_cb')]]
        await edit_or_send_message(context, chat_id, message_id, stats_text, InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(stats_text, parse_mode='HTML')


async def manage_owner_emails_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan menu manajemen email owner."""
    query = update.callback_query
    chat_id = query.message.chat.id
    message_id = query.message.message_id
    
    if query.from_user.id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
    
    email_list = get_owner_emails_list()
    
    text = f"📧 **Kelola Email Owner ({len(email_list)} terdaftar)**\n\n"
    if email_list:
        text += "Daftar Email Owner Terdaftar:\n"
        for i, email in email_list:
            text += f" • {i+1}. <code>{email}</code>\n"
    else:
        text += "Belum ada email owner yang terdaftar."
        
    keyboard = [
        [InlineKeyboardButton("➕ Tambah Email Baru", callback_data='add_owner_email_cb')],
        [InlineKeyboardButton("🗑️ Hapus Email", callback_data='delete_owner_email_menu_cb')] if email_list else [],
        [InlineKeyboardButton("⬅️ Kembali ke Menu Owner", callback_data='owner_menu_cb')]
    ]
    
    await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))

async def add_owner_email_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Memulai state untuk menambahkan email owner."""
    query = update.callback_query
    chat_id = query.message.chat.id
    
    await query.answer()
    
    # Reset state lama, atur state baru untuk Owner
    USER_STATE.pop(chat_id, None)
    USER_STATE[chat_id] = {'step': 'waiting_for_owner_email', 'timestamp': time.time()}
    
    await context.bot.send_message(
        chat_id, 
        "📝 **TAMBAH EMAIL OWNER**\n\n"
        "Silakan masukkan alamat email Gmail yang akan digunakan bot untuk mengirim banding."
    )

async def delete_owner_email_menu_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan tombol untuk menghapus email owner."""
    query = update.callback_query
    chat_id = query.message.chat.id
    message_id = query.message.message_id
    
    if query.from_user.id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
    
    email_list = get_owner_emails_list()
    if not email_list:
        return await manage_owner_emails_cb(update, context)
        
    text = "🗑️ **Pilih email Owner yang ingin dihapus:**"
    keyboard = []
    
    for i, email in email_list:
        keyboard.append([InlineKeyboardButton(f"Hapus {email}", callback_data=f'del_owner_email_{i}')])
        
    keyboard.append([InlineKeyboardButton("⬅️ Kembali", callback_data='manage_owner_emails_cb')])
    
    await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))

async def delete_owner_email_confirm_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menghapus email owner berdasarkan indeks."""
    global FROM_EMAIL, APP_PASSWORD
    query = update.callback_query
    chat_id = query.message.chat.id
    
    await query.answer()
    
    try:
        index_to_delete = int(query.data.split('_')[-1])
        
        if 0 <= index_to_delete < len(FROM_EMAIL):
            deleted_email = FROM_EMAIL.pop(index_to_delete)
            APP_PASSWORD.pop(index_to_delete)
            save_credentials({})
            
            await context.bot.send_message(chat_id, f"✅ Email Owner <code>{deleted_email}</code> berhasil dihapus.", parse_mode='HTML')
        else:
            await context.bot.send_message(chat_id, "⚠️ Indeks email tidak valid.")
            
    except Exception as e:
        logger.error(f"Gagal menghapus email owner: {e}")
        await context.bot.send_message(chat_id, f"❌ Terjadi kesalahan saat menghapus email: {e}")

    await manage_owner_emails_cb(update, context)


async def check_all_emails_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menampilkan semua email terdaftar (Owner dan User)."""
    query = update.callback_query
    chat_id = query.message.chat.id
    message_id = query.message.message_id
    
    if query.from_user.id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")

    owner_emails = FROM_EMAIL
    user_emails = []
    
    # Kumpulkan semua email dari user_credentials
    for user_id, creds in USER_CREDENTIALS.items():
        for cred in creds:
            user_emails.append(f"<code>{cred['email']}</code> (User ID: {user_id})")
            
    total_emails = len(owner_emails) + len(user_emails)
    
    text = f"📧 **DAFTAR SEMUA EMAIL TERDAFTAR ({total_emails} total)**\n\n"
    
    text += "--- EMAIL OWNER ---\n"
    if owner_emails:
        for i, email in enumerate(owner_emails):
            text += f" {i+1}. <code>{email}</code>\n"
    else:
        text += "Tidak ada email Owner terdaftar.\n"
        
    text += "\n--- EMAIL USER (+Limit) ---\n"
    if user_emails:
        for email_info in user_emails:
            text += f" • {email_info}\n"
    else:
        text += "Tidak ada email User terdaftar.\n"
        
    keyboard = [[InlineKeyboardButton("⬅️ Menu Owner", callback_data='owner_menu_cb')]]
    
    await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))


async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menangani semua callback query dari inline keyboard."""
    query = update.callback_query
    chat_id = query.message.chat.id
    data = query.data
    message_id = query.message.message_id
    user_id = query.from_user.id
    
    # query.answer() dipindahkan ke dalam logika pengecekan untuk memastikan respons yang benar

    # --- MENU UTAMA BANDING ---
    if data == 'banding_menu_cb':
        await query.answer()
        USER_STATE.pop(chat_id, None)
        keyboard = [
            [InlineKeyboardButton("🚨 Fix Merah (Cepat)", callback_data='fix_merah_cb')],
            [InlineKeyboardButton("⬅️ Menu Utama", callback_data='main_menu_cb')],
        ]
        text = "📝 Menu Banding WhatsApp\nPilih jenis banding yang ingin Anda kirimkan:"
        
        await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))

    # --- ALUR FIX MERAH ---
    elif data == 'fix_merah_cb':
        await query.answer()
        # Kita tidak edit pesan foto, tapi kirim pesan teks untuk menerima input
        await context.bot.send_message(chat_id, "Silakan masukkan nomor telepon yang ingin di banding (Contoh: +62812xxxxxx). Bot akan langsung mengirim ke support dengan subjek default dan lampiran data.")
        USER_STATE[chat_id] = {'step': 'waiting_for_number_fix_merah', 'timestamp': time.time()} 
        
    # --- PENAMBAHAN LIMIT (Dua Opsi) ---
    elif data == 'increase_limit_cb':
        await query.answer()
        USER_STATE.pop(chat_id, None) 

        text = """
🔓 <b>Tambah Limit Banding</b>

Pilih cara Anda ingin menambah limit:

1. <b>Daftarkan Email Bot (+5 Limit)</b>: Anda bisa menambahkan email Gmail beserta App Password untuk digunakan oleh bot secara acak. Setelah diverifikasi, limit Anda akan bertambah <b>+5</b>.
2. <b>Beli Manual ke Owner</b>: Hubungi Owner untuk pembelian limit secara langsung.
"""
        keyboard = [
            [InlineKeyboardButton("➕ Daftarkan Email Bot (+5 Limit)", callback_data='start_limit_add_cb')],
            [InlineKeyboardButton("🧑‍💻 Beli Limit ke Owner", callback_data='beli_limit_owner_cb')],
            [InlineKeyboardButton("📚 Bantuan App Password", callback_data='help_app_password_cb')],
            [InlineKeyboardButton("⬅️ Menu Utama", callback_data='main_menu_cb')],
        ]
        
        await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))
        
    elif data == 'start_limit_add_cb':
        await query.answer()
        # Kirim pesan teks terpisah untuk menerima input email
        await context.bot.send_message(chat_id, "Silakan masukkan alamat email Gmail Anda yang akan digunakan bot untuk mengirim banding.")
        USER_STATE[chat_id] = {'step': 'waiting_for_user_email', 'timestamp': time.time()}

    elif data == 'beli_limit_owner_cb':
        await query.answer()
        text = """
💳 <b>Beli Limit Manual</b>

Silakan hubungi Owner (@ArdzzOfficial) untuk menyelesaikan transaksi pembelian limit.

Setelah pembayaran, berikan <b>User ID</b> Anda (gunakan tombol Cek ID Saya di Menu Utama) kepada Owner. Owner akan menambahkan limit Anda secara manual menggunakan perintah: <code>/addlimit [ID_User] [Jumlah]</code>
"""
        keyboard = [
            [InlineKeyboardButton("🧑‍💻 Hubungi Owner", url="https://t.me/ArdzzOfficial")],
            [InlineKeyboardButton("⬅️ Kembali", callback_data='increase_limit_cb')]
        ]
        await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))

    elif data == 'help_app_password_cb':
        await query.answer()
        help_text = "🔑 <b>Apa itu App Password?</b>\n\nApp Password adalah kode unik yang memungkinkan aplikasi (seperti bot ini) mengakses akun Gmail Anda tanpa menggunakan password utama Anda.\n\n<b>Cara Membuat:</b>\n1. Buka Akun Google Anda.\n2. Pilih Keamanan.\n3. Di bagian 'Cara Anda login ke Google', klik Verifikasi 2 Langkah (harus aktif).\n4. klik link ini(https://myaccount.google.com/apppasswords) kemudian masuk ke akun anda.\n5.Pilih 'Sandi Aplikasi' dan buat sandi baru (Pilih Aplikasi: 'Lainnya', ketik 'Telegram Bot').\n\nGunakan App Password ini, BUKAN password Gmail utama Anda. jika masih bingung silahkan hubungi owner"
        keyboard = [[InlineKeyboardButton("⬅️ Kembali", callback_data='increase_limit_cb')]]
        await edit_or_send_message(context, chat_id, message_id, help_text, InlineKeyboardMarkup(keyboard))

    # --- OWNER MENU ---
    elif data == 'owner_menu_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        text = "⚙️ Menu Owner\n\nPilih pengaturan yang akan dikelola:"
        keyboard = [
            [InlineKeyboardButton("📊 Cek Statistik", callback_data='stats_cb')],
            [InlineKeyboardButton("📧 Kelola Email Bot", callback_data='manage_owner_emails_cb')],
            [InlineKeyboardButton("👀 Cek Semua Email", callback_data='check_all_emails_cb')],
            [InlineKeyboardButton("⬅️ Menu Utama", callback_data='main_menu_cb')],
        ]
        await edit_or_send_message(context, chat_id, message_id, text, InlineKeyboardMarkup(keyboard))

    # --- CEK ID SAYA (MODIFIKASI: Hanya Menampilkan ID) ---
    elif data.startswith('my_id_cb_'):
        await query.answer("Mengirim ID Anda...", show_alert=False)
        
        user_id = query.from_user.id
        
        # Kirim pesan baru ke pengguna yang hanya berisi ID
        await context.bot.send_message(
            chat_id,
            f"ID Anda:\n<code>{user_id}</code>", 
            parse_mode='HTML'
        )
        
        # Kembalikan tampilan ke menu utama
        welcome_text = (
            f"Halo! Saya Bot Banding WhatsApp milik Owner @ArdzzOfficial.\n\n"
            f"Gunakan menu di bawah untuk mulai mengirim Banding Fix Merah atau untuk menambah limit Anda."
        )
        keyboard = get_main_menu_keyboard(user_id)
        # Lakukan edit pesan ke menu utama (seperti sebelumnya)
        await edit_or_send_message(context, chat_id, message_id, welcome_text, keyboard)
        return
        
    # --- STATS CB ---
    elif data == 'stats_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        await stats_command(update, context)

    # --- FITUR OWNER EMAIL BARU ---
    elif data == 'manage_owner_emails_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        await manage_owner_emails_cb(update, context)

    elif data == 'add_owner_email_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        await add_owner_email_cb(update, context)

    elif data == 'delete_owner_email_menu_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        await delete_owner_email_menu_cb(update, context)
        
    elif data.startswith('del_owner_email_'):
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        # query.answer() dipanggil di dalam delete_owner_email_confirm_cb
        await delete_owner_email_confirm_cb(update, context)

    # --- FITUR CEK SEMUA EMAIL BARU ---
    elif data == 'check_all_emails_cb':
        if user_id != OWNER_ID: return await query.answer("❌ Akses Ditolak.")
        await query.answer()
        await check_all_emails_cb(update, context)

# =====================================================================
# === MAIN EXECUTION ==================================================
# =====================================================================

def main():
    """Menjalankan bot."""
    if not TELEGRAM_TOKEN:
        logger.error("TELEGRAM_TOKEN tidak ditemukan. Pastikan .env sudah terisi.")
        return

    # Pengecekan keamanan token
    if hash(TELEGRAM_TOKEN) != VERIFIED_TOKEN_HASH:
        logger.error("❌ ERROR KEAMANAN: Token TELEGRAM_TOKEN telah diubah/tidak valid. Skrip dihentikan.")
        return 
        
    global USER_CREDENTIALS
    USER_CREDENTIALS = load_credentials()

    def graceful_exit(signum, frame):
        logger.info("Menerima sinyal shutdown OS...")
        sys.exit(0)
        
    if IS_MAIN_BOT:
        signal.signal(signal.SIGINT, graceful_exit)
        signal.signal(signal.SIGTERM, graceful_exit)

    print_figlet_banner("ArdzOffc") 
    
    run_bot(TELEGRAM_TOKEN, is_main=True)

if __name__ == "__main__":
    main()

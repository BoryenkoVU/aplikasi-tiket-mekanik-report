import os
import json
from flask import Flask, render_template, request, redirect, url_for
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, timedelta, time  
import requests
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv

# Ambil data dari file .env jika dijalankan di laptop lokal
load_dotenv()

app = Flask(__name__)

# =====================================================================
# 🔒 BRANKAS RAHASIA (ENVIRONMENT VARIABLES)
# =====================================================================
# Nilai asli token ditarik dari sistem server, bukan ditulis manual di sini
IMGBB_API_KEY = os.environ.get("IMGBB_API_KEY")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CONTACT_BOOK = { "DAS_GROUP": "-1003847385701" }

# Mengonversi string JSON credentials dari server menjadi dictionary Python
google_creds_raw = os.environ.get("GOOGLE_CREDENTIALS_JSON")
if not google_creds_raw:
    raise ValueError("Error: GOOGLE_CREDENTIALS_JSON tidak ditemukan di Environment Variables!")

creds_dict = json.loads(google_creds_raw)

# Akses Google Sheets menggunakan Service Account Info (Info Dict)
SCOPES = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
client = gspread.authorize(creds)
sheet = client.open("ticket").sheet1
# =====================================================================

# 🟢 FUNGSI PENERJEMAH TANGGAL PINTAR (ANTI-CRASH)
def safe_parse_date(date_str):
    if not date_str or date_str == "-":
        return datetime.now()
    formats = [
        "%Y-%m-%d %H:%M:%S", 
        "%m/%d/%Y %H:%M:%S", 
        "%m/%d/%Y %H:%M", 
        "%d/%m/%Y %H:%M:%S", 
        "%d/%m/%Y %H:%M"
    ]
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    return datetime.now()

# 🟢 VARIABLE CACHE ANALITIK (RAM SERVER)
CACHED_CHART_DATA = {
    "raw_tickets": [], 
    "bagian": {"labels": [], "values": []},
    "mesin": {"labels": [], "values": []},
    "detail": {"labels": [], "values": []},
    "mekanik": {"labels": [], "values": []}
}

# 🟢 FUNGSI UPLOAD FOTO KE CLOUD IMGBB
def upload_ke_imgbb(base64_string):
    if not base64_string or base64_string == "-":
        return "Tidak ada foto", "-"
    try:
        b64_data = base64_string.split(",")[1] if "," in base64_string else base64_string
        url = "https://api.imgbb.com/1/upload"
        payload = {"key": IMGBB_API_KEY, "image": b64_data}
        res = requests.post(url, data=payload)
        
        if res.status_code == 200:
            link_foto = res.json()["data"]["url"]
            rumus_excel = f'=HYPERLINK("{link_foto}", "🖼️ Lihat Foto")'
            return rumus_excel, link_foto
            
        return "Gagal Upload API", "-"
    except Exception as e:
        print("Error ImgBB:", e)
        return "Error Upload", "-"

# --- FUNGSI SLA ---
def hitung_menit_kerja_nyata(start, end):
    if start > end: return 0
    total_detik = 0
    hari_ini = start.date()
    hari_akhir = end.date()
    
    while hari_ini <= hari_akhir:
        jam_buka = datetime.combine(hari_ini, time(7, 0, 0))
        jam_tutup = datetime.combine(hari_ini, time(17, 0, 0))
        aktif_start = max(start, jam_buka)
        aktif_end = min(end, jam_tutup)
        if aktif_start < aktif_end:
            total_detik += (aktif_end - aktif_start).total_seconds()
        hari_ini += timedelta(days=1)
        
    return int(total_detik)

def kirim_notif_telegram(pesan):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for chat_id in CONTACT_BOOK.values():
        if chat_id == "0": continue 
        try:
            params = { "chat_id": chat_id, "message_thread_id": "12", "text": pesan, "parse_mode": "HTML", "disable_web_page_preview": "False" }
            requests.get(url, params=params, timeout=5)
        except: pass

# 🟢 PATROLI PENDING
def patroli_tiket_pending():
    try:
        waktu_sekarang_jam = datetime.now()
        jam_menit = (waktu_sekarang_jam.hour, waktu_sekarang_jam.minute)
        if not ((7, 00) <= jam_menit < (17, 00)): return 
            
        semua_data = sheet.get_all_values()
        if len(semua_data) <= 1: return 
        waktu_sekarang = datetime.now()
        
        for index, row in enumerate(semua_data):
            if index == 0: continue 
            while len(row) < 18: row.append("-") 
            
            if row[7].strip().upper() == "PENDING":
                waktu_submit = safe_parse_date(row[1])
                terakhir_diingatkan = row[11].strip()
                
                if terakhir_diingatkan == "" or terakhir_diingatkan == "-": 
                    waktu_acuan = waktu_submit
                else:
                    waktu_acuan = safe_parse_date(terakhir_diingatkan)
                
                if (waktu_sekarang - waktu_acuan).total_seconds() >= 20:
                    total_selisih_detik = (waktu_sekarang - waktu_submit).total_seconds()
                    total_menit_pending = int(total_selisih_detik // 60)
                    total_detik_sisa = int(total_selisih_detik % 60)
                    
                    if total_menit_pending > 0:
                        teks_durasi = f"{total_menit_pending} menit {total_detik_sisa} detik"
                    else:
                        teks_durasi = f"{total_detik_sisa} detik"
                    
                    pesan_tele = (
                        f"🚨 <b>REMINDER APPROVAL!</b>\n"
                        f"Status: <b>Belum di-approve selama {teks_durasi}</b>\n"
                        f"ID: {row[0]}\n"
                        f"Mesin: {row[3]}\n"
                        f"Detail: {row[4]}"
                    )
                    kirim_notif_telegram(pesan_tele)
                    sheet.update_cell(index + 1, 12, waktu_sekarang.strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        print(f"Gagal patroli pending: {e}")

# 🟢 REFRESH CACHE ANALITIK
def perbarui_cache_analitik_internal():
    global CACHED_CHART_DATA
    try:
        semua_data = sheet.get_all_values()
        if len(semua_data) <= 1: return
        
        semua_tiket = semua_data[1:]
        
        hitung_bagian = {}
        hitung_mesin = {}
        hitung_detail = {}
        hitung_mekanik = {}
        list_tiket_mentah = [] 
        
        for row in semua_tiket:
            while len(row) < 18: row.append("-") 
            
            val_waktu = row[1].strip()    
            val_bagian = row[2].strip()    
            val_mesin = row[3].strip()     
            val_detail = row[4].strip()
            val_tipe = row[5].strip()       
            val_respond = row[9].strip()    
            val_mekanik = row[10].strip()   
            val_repair = row[15].strip()    
            val_total = row[16].strip()     
            
            list_tiket_mentah.append({
                "waktu": val_waktu,
                "bagian": val_bagian,
                "mesin": val_mesin,
                "detail": val_detail,
                "tipe": val_tipe if val_tipe != "" else "-",
                "mekanik": val_mekanik if val_mekanik.upper() != "BELUM DIISI" else "-",
                "respond": val_respond,
                "repair": val_repair,
                "total": val_total
            })
            
            if val_bagian != "-" and val_bagian != "":
                hitung_bagian[val_bagian] = hitung_bagian.get(val_bagian, 0) + 1
            if val_mesin != "-" and val_mesin != "":
                hitung_mesin[val_mesin] = hitung_mesin.get(val_mesin, 0) + 1
            if val_detail != "-" and val_detail != "":
                hitung_detail[val_detail] = hitung_detail.get(val_detail, 0) + 1
            if val_mekanik != "-" and val_mekanik != "" and val_mekanik.upper() != "BELUM DIISI":
                hitung_mekanik[val_mekanik] = hitung_mekanik.get(val_mekanik, 0) + 1
        
        CACHED_CHART_DATA = {
            "raw_tickets": list_tiket_mentah, 
            "bagian": {"labels": list(hitung_bagian.keys()), "values": list(hitung_bagian.values())},
            "mesin": {"labels": list(hitung_mesin.keys()), "values": list(hitung_mesin.values())},
            "detail": {"labels": list(hitung_detail.keys()), "values": list(hitung_detail.values())},
            "mekanik": {"labels": list(hitung_mekanik.keys()), "values": list(hitung_mekanik.values())}
        }
    except Exception as e:
        pass

try: perbarui_cache_analitik_internal()
except: pass

scheduler = BackgroundScheduler()
scheduler.add_job(func=patroli_tiket_pending, trigger="interval", seconds=10)
scheduler.add_job(func=perbarui_cache_analitik_internal, trigger="interval", seconds=30)
scheduler.start()

@app.route('/')
def home(): return render_template('index.html')

@app.route('/report')
def halaman_report(): return render_template('report.html')

@app.route('/api/chart-data')
def api_chart_data(): return CACHED_CHART_DATA

# 🟢 SUBMIT TIKET BARU (Formasi Kotak 18 Kolom A-R)
@app.route('/submit', methods=['POST'])
def submit_tiket():
    bagian = request.form.get('bagian_mesin')
    mesin = request.form.get('nama_mesin')
    detail = request.form.get('detail_rusak')
    tipe_jenis = request.form.get('tipe_jenis') 
    
    foto_b64 = request.form.get('foto_base64')
    rumus_excel_foto, link_foto = upload_ke_imgbb(foto_b64)
    
    waktu = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ticket_id = "TKT-" + datetime.now().strftime("%Y%m%d%H%M%S")
    
    sheet.append_row([
        ticket_id, waktu, bagian, mesin, detail, tipe_jenis, rumus_excel_foto, 
        "PENDING", "-", "-", "-", "-", "-", "PENDING", "-", "-", "-", "-"
    ], value_input_option="USER_ENTERED") 
    
    pesan_baru = (
        f"⚠️ <b>TIKET BARU!</b>\n"
        f"ID: {ticket_id}\n"
        f"Waktu Lapor: {waktu}\n"
        f"Bagian: {bagian}\n"
        f"Mesin: {mesin}\n"
        f"Detail: {detail}\n"
        f"Tipe: {tipe_jenis}\n\n"
        f"📸 <b>Bukti Foto:</b> <a href='{link_foto}'>Klik untuk melihat</a>"
    )
    kirim_notif_telegram(pesan_baru)
    return redirect(url_for('home', success='true'))

# 🟢 APPROVE TIKET
@app.route('/approve/<ticket_id>', methods=['POST'])
def approve_tiket(ticket_id):
    nama_mekanik = request.form.get('nama_mekanik')
    alasan = request.form.get('alasan_telat') or "-"
    semua_data = sheet.get_all_values()
    
    for index, row in enumerate(semua_data):
        if row[0] == ticket_id:
            waktu_awal = safe_parse_date(row[1])
            waktu_app = datetime.now()
            
            total_detik = hitung_menit_kerja_nyata(waktu_awal, waktu_app)
            jam = total_detik // 3600
            menit = (total_detik % 3600) // 60
            detik = total_detik % 60
            durasi_format = f"{jam:02d}:{menit:02d}:{detik:02d}"
            
            sheet.update_cell(index + 1, 8, "APPROVED")                                
            sheet.update_cell(index + 1, 9, waktu_app.strftime("%Y-%m-%d %H:%M:%S"))   
            sheet.update_cell(index + 1, 10, durasi_format)                             
            sheet.update_cell(index + 1, 11, nama_mekanik)                              
            sheet.update_cell(index + 1, 13, alasan)                                    
            sheet.update_cell(index + 1, 14, "REPAIRING")                               
            
            pesan_tele = (
                f"🛠️ <b>PROSES REPAIR DIMULAI</b>\n"
                f"ID: {ticket_id}\n"
                f"Mesin: {row[3]}\n"
                f"Waktu Approval: {durasi_format}\n"
                f"Mekanik: {nama_mekanik}"
            )
            kirim_notif_telegram(pesan_tele)
            break
    return redirect(url_for('halaman_mekanik'))

@app.route('/upload_foto/<ticket_id>')
def halaman_upload_foto(ticket_id):
    semua_data = sheet.get_all_values()
    tiket_terpilih = None
    
    for index, row in enumerate(semua_data):
        if index == 0: continue
        if row[0] == ticket_id:
            while len(row) < 18: row.append("-") 
            tiket_terpilih = row
            break
            
    if not tiket_terpilih:
        return "<h1>❌ Tiket tidak ditemukan!</h1><a href='/mekanik'>Kembali</a>", 404
        
    return render_template('upload_foto.html', t=tiket_terpilih)

# 🟢 DONE TIKET
@app.route('/done/<ticket_id>', methods=['POST'])
def done_tiket(ticket_id):
    foto_selesai_b64 = request.form.get('foto_selesai_base64')
    rumus_excel_selesai, link_foto_selesai = upload_ke_imgbb(foto_selesai_b64)
    
    semua_data = sheet.get_all_values()
    
    for index, row in enumerate(semua_data):
        if row[0] == ticket_id:
            waktu_submit = safe_parse_date(row[1]) 
            waktu_app = safe_parse_date(row[8]) 
            waktu_done = datetime.now()                                       
            
            detik_respond = hitung_menit_kerja_nyata(waktu_submit, waktu_app)
            detik_repair = hitung_menit_kerja_nyata(waktu_app, waktu_done)
            
            jam_r = detik_repair // 3600
            menit_r = (detik_repair % 3600) // 60
            det_r = detik_repair % 60
            durasi_repair = f"{jam_r:02d}:{menit_r:02d}:{det_r:02d}"

            detik_total = detik_respond + detik_repair
            jam_t = detik_total // 3600
            menit_t = (detik_total % 3600) // 60
            det_t = detik_total % 60
            total_waktu_format = f"{jam_t:02d}:{menit_t:02d}:{det_t:02d}"
            
            sheet.update_cell(index + 1, 14, "DONE")                                    
            sheet.update_cell(index + 1, 15, waktu_done.strftime("%Y-%m-%d %H:%M:%S"))  
            sheet.update_cell(index + 1, 16, durasi_repair)                             
            sheet.update_cell(index + 1, 17, total_waktu_format)                        
            sheet.update(range_name=f'R{index + 1}', values=[[rumus_excel_selesai]], value_input_option='USER_ENTERED')
            
            pesan_tele = (
                f"✅ <b>REPAIR SELESAI (DONE)</b>\n"
                f"ID: {ticket_id}\n"
                f"Mesin: {row[3]}\n"
                f"Durasi Repair: {durasi_repair}\n"
                f"Total Waktu: {total_waktu_format}\n\n"
                f"📸 <b>Bukti Selesai:</b> <a href='{link_foto_selesai}'>Klik untuk melihat</a>"
            )
            kirim_notif_telegram(pesan_tele)
            break
    return redirect(url_for('halaman_mekanik'))

# 🟢 DASHBOARD MEKANIK (DITAMBAHKAN AGAR TIDAK CRASH)
@app.route('/mekanik')
def halaman_mekanik():
    try:
        semua_data = sheet.get_all_values()
        if len(semua_data) <= 1:
            return render_template('mekanik.html', tickets=[])
            
        baris_tiket = semua_data[1:]
        list_tiket = []
        
        for row in baris_tiket:
            while len(row) < 18: 
                row.append("-")
            list_tiket.append(row)
            
        list_tiket.reverse() 
        
        return render_template('mekanik.html', tickets=list_tiket)
    except Exception as e:
        return f"<h1>❌ Gagal memuat data dashboard mekanik: {e}</h1>", 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True, use_reloader=False)
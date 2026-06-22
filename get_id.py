import requests
import time

# --- PAKE TOKEN BOT LU ---
TOKEN = "8260937597:AAEGOi6Mi1MZpB-Skh8BxmBZ0Uue89UlZUk"
url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"

print("--- BOT ID SCANNER ---")
print("Lagi nunggu pesan 'Start' dari user...")

last_update_id = 0

while True:
    try:
        response = requests.get(url, params={"offset": last_update_id + 1}).json()
        
        if response.get('result'):
            for update in response['result']:
                last_update_id = update['update_id']
                chat = update['message']['chat']
                print(f"\n✅ KETEMU!")
                print(f"Nama: {chat.get('first_name')}")
                print(f"ID: {chat['id']}")
                print("-" * 20)
                print("Copy ID di atas, masukin ke CONTACT_BOOK di Ticketapp.py")
        
        time.sleep(2) 
    except Exception as e:
        print(f"Error: {e}")
        break
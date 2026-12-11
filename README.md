# CapCut Auto Editor

Aplikasi desktop Windows (Python 3.11+) untuk membuat draft project **CapCut Desktop (International)** secara otomatis dan batch dari folder script, footage, musik, dan SFX.

> **Catatan:** Aplikasi hanya menghasilkan folder draft CapCut (`draft_content.json` & `draft_meta_info.json`) melalui `pycapcut`. Pengguna membuka draft di CapCut Desktop dan melakukan export secara manual.

## Prasyarat Sistem
- **Windows 10/11** dengan **Python 3.11+**
- **CapCut Desktop** terpasang (terverifikasi pada CapCut `9.9.0.4252`)
- **FFmpeg & FFprobe** tersedia di `PATH` sistem
- Koneksi internet untuk generasi awal voiceover **Edge-TTS** (hasil tersimpan di cache per paragraf)

## Instalasi & Menjalankan

```powershell
# 1. Buat dan aktifkan virtual environment
python -m venv .venv
.\.venv\Scripts\activate

# 2. Pasang dependensi
pip install -r requirements.txt

# 3. (Opsional) Jalankan pemeriksaan lingkungan Tahap 0
python tahap0_check.py

# 4. Jalankan aplikasi GUI
python main.py
```

## Struktur Folder Input

Siapkan 4 folder input (diatur pada tab **Pengaturan** dan disimpan ke `config.json`):

```text
scripts/
  video_satu.txt
  video_dua.txt
footage/
  video_satu/
    01.mp4
    02.mov
    03.mp4
  video_dua/
    1.mp4
    2.mp4
music/
  bgm_01.mp3
sfx/
  whoosh.wav
```

### Aturan Pencocokan & Timeline
1. **Paragraf Script:** File `.txt` dibaca dengan UTF-8 (fallback encoding otomatis). Paragraf dipisahkan oleh baris kosong; jika tidak ada baris kosong, tiap baris dianggap satu paragraf.
2. **Pencocokan Footage:** Paragraf ke-`N` dicocokkan dengan file bernomor `N` (`01.mp4`, `1.mov`, `003.mkv`, dll.). Jumlah dan nomor harus tepat sama; jika ada nomor hilang, berlebih, atau ganda, video ditolak dengan pesan jelas dan batch lanjut ke video lain.
3. **Alokasi Durasi (`00:15` – `30:00`):**
   - **Proporsional (default):** `s_i = target * v_i / total_v`
   - **Bagi rata:** `s_i = target / jumlah_footage`
   - Slot rata-rata minimum `1,5` detik.
4. **Voiceover (`edge-tts`):** Suara `en-US-GuyNeural` atau `en-US-JennyNeural`, cache per paragraf di `cache/tts/`. Jika suara > slot, dipercepat dengan FFmpeg `atempo` (tanpa ubah pitch) hingga batas `max_voice_speed` (default `1.25x`).
5. **Footage:** Footage lebih pendek dari slot ditolak (tidak di-loop/freeze frame). Footage lebih panjang dipercepat (`1.0x` s.d. `max_speed`, default `2.0x`) lalu dipotong dari awal / tengah / acak. Rasio berbeda otomatis *scale-to-fill* dan *crop* tengah.
6. **Transisi, SFX, Musik, & Subtitle:** Transisi acak `pycapcut` (maks `20%` slot terpendek di sekitarnya) + SFX acak di tiap batas klip tanpa menggeser sinkronisasi voiceover dan subtitle. Musik latar dipilih acak, di-loop/dipotong sepanjang video (volume default `15%`, fade in `1s`, fade out `2s`). Subtitle dipecah per kalimat maksimal 2 baris per tampilan.

## Data Contoh (`sample_data/`)
Tersedia contoh siap pakai pada folder `sample_data/`:
- `sample_data/scripts/morning_routine.txt`
- `sample_data/footage/morning_routine/` (`01.mp4`, `02.mp4`, `3.mov`)
- `sample_data/music/calm_loop.wav`
- `sample_data/sfx/whoosh.wav`

## Menjalankan Unit Test

```powershell
pytest -v
```

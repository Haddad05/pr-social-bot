# PR.social Worker Bot v1 (Termux) — Otomasi Penuh

Bot yang mengambil tugas **Like** dan **Follow** Instagram dari PR.social
Worker API dan mengeksekusinya **otomatis** memakai library
[instagrapi](https://github.com/subzeroid/instagrapi). Kamu hanya
menyalakan dan mematikan bot di Termux.

## ⚠️ Peringatan risiko — baca dulu

Otomasi like/follow **melanggar Ketentuan Layanan Instagram**. Akun yang
dipakai berisiko:

- diminta verifikasi / **checkpoint**,
- **pembatasan aksi** (tidak bisa like/follow sementara),
- sampai **banned permanen**.

Risiko ini nyata terutama untuk **digitalstoreee.id yang juga akun
toko** — kalau akun itu kena banned, kamu kehilangan akun toko sekaligus.
**Sangat disarankan memakai akun khusus tugas** yang terpisah dari akun
toko utama.

Bot ini sudah memakai pengaman (batas aksi rendah, jeda acak antar aksi,
jam istirahat malam, berhenti total saat ada challenge), tetapi
pengaman **mengurangi** risiko, bukan menghilangkannya. **Kamu
menjalankan bot ini atas risiko sendiri.**

Kalau mau mode aman tanpa otomasi Instagram, set `AUTO_EXECUTE=false`
di `.env`: bot hanya menampilkan tugas, kamu like/follow manual di
aplikasi Instagram lalu tekan Enter untuk melapor.

## Cara kerja

1. Bot mengecek `/accounts/confirm` dan `/accounts/limits` di PR.social.
2. Akun yang belum terkonfirmasi dilewati otomatis.
3. Bot mengambil order Like lalu Follow untuk akun terkonfirmasi
   (saat ini: **digitalstoreee.id**).
4. Tugas dieksekusi otomatis via instagrapi memakai session login lokal.
5. Setelah jeda acak wajar (20–60 detik), bot melapor ke PR.social
   (`/report`) dan menampilkan hasilnya.
6. Cooldown server (`empty`/`flood`) dihormati; delay 15 detik antar
   pengambilan tugas; jam 23.00–06.00 WIB bot berhenti mengambil tugas.

### Pengaman akun bawaan

- Batas internal: maks. **20 like/jam** dan **10 follow/jam**
  (lebih rendah dari batas PR.social).
- Jeda acak **45–180 detik** antar aksi Instagram.
- **Jam istirahat malam** 23.00–06.00: tidak mengambil tugas.
- Bila Instagram mengembalikan **challenge / checkpoint / rate-limit /
  feedback_required**, bot **berhenti total** dengan peringatan jelas
  dan **tidak** mencoba login ulang otomatis.
- Aksi gagal tidak di-retry membabi buta (maks. 1 retry khusus error
  jaringan).

## Install di Termux (langkah demi langkah)

Buka Termux, jalankan satu per satu:

```bash
pkg update && pkg upgrade
pkg install python git
git clone <URL-REPO-GITHUB-KAMU>
cd pr-social-bot
pip install -r requirements.txt
cp .env.example .env
nano .env
```

Di `.env`, isi token PR.social kamu:

```
PR_SOCIAL_API_TOKEN=token_kamu_di_sini
ACCOUNTS=digitalstoreee.id
AUTO_EXECUTE=true
```

Simpan dengan `Ctrl+O`, Enter, lalu `Ctrl+X`.

Opsional, untuk notifikasi tugas di HP:

```bash
pkg install termux-api
```

(lalu pasang juga aplikasi **Termux:API** dari F-Droid/Play Store).

## Login Instagram pertama kali (sekali saja)

```bash
python bot.py --login digitalstoreee.id
```

- Password diminta lewat `getpass`: **tidak ditampilkan di layar dan
  TIDAK disimpan** di mana pun.
- Yang disimpan hanya file session lokal `session_digitalstoreee.id.json`.
- **Jangan bagikan/commit file session itu** — isinya setara akses login.
  File ini sudah masuk `.gitignore`.
- Bila Instagram meminta verifikasi/challenge saat login, selesaikan
  dulu di aplikasi Instagram resmi, lalu coba lagi nanti. Jangan memaksa
  login berulang-ulang.

## Menyalakan dan mematikan bot

```bash
python bot.py     # nyalakan — bot bekerja sendiri
```

- **Ctrl+C** = matikan bot dengan bersih.
- Log berjalan tampil di layar dan tersimpan di `bot.log`
  (token/password tidak pernah ditulis ke log).

Mode lain:

```bash
python bot.py --dry-run   # demo alur + simulasi eksekusi, tanpa API/IG
python bot.py --once      # satu putaran saja lalu keluar
```

## Menambah akun imusxxz1 nanti

Setelah **imusxxz1 terkonfirmasi** di PR.social (ujian like pertamanya
lolos):

```bash
python bot.py --login imusxxz1
```

lalu ubah baris `ACCOUNTS` di `.env` menjadi:

```
ACCOUNTS=digitalstoreee.id,imusxxz1
```

dan jalankan ulang bot. Selama imusxxz1 belum terkonfirmasi, bot
melewatinya otomatis walaupun sudah ditulis di `ACCOUNTS`.

## Peringatan keamanan

- **JANGAN commit `.env` dan `session_*.json` ke GitHub.**
  `.gitignore` sudah mengecualikannya — jangan dihapus.
- **JANGAN bagikan token PR.social** ke siapa pun, termasuk lewat chat.
- Password Instagram tidak pernah ditulis di kode/`.env`/repo — hanya
  dimasukkan sekali saat `--login` lewat `getpass`.
- Jangan menaikkan batas aksi di `.env` secara agresif; semakin cepat
  bot beraksi, semakin besar risiko checkpoint/banned.
- API PR.social dibatasi 60 request/menit per key; cooldown
  `empty`/`flood` wajib dihormati (bot sudah melakukannya).

## Struktur file

| File               | Isi                                               |
| ------------------ | ------------------------------------------------- |
| `bot.py`           | Program utama + eksekutor instagrapi              |
| `.env.example`     | Contoh konfigurasi (salin menjadi `.env`)         |
| `requirements.txt` | Dependensi: `requests`, `instagrapi`              |
| `.gitignore`       | Mengecualikan `.env`, session, dan log dari Git   |
| `README.md`        | Dokumen ini                                       |

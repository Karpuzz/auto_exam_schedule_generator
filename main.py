import streamlit as st
import pandas as pd
from datetime import datetime, time, timedelta
import io
import uuid
import logging

# --- LOGLAMA ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s')
logger = logging.getLogger("SinavPlanlayici")

# --- DOĞRULAMA YARDIMCILARI ---

# Excel sütun eşleme — kullanıcının dosyasındaki sütun adları farklı olabilir
REQUIRED_COLUMNS = {
    'ders_adi': ['Dersin adı', 'Ders Adı', 'ders_adi', 'DERS ADI', 'Ders adı', 'Ders'],
    'ogretim_elemani': ['Dersi veren öğretim elemanı', 'Hoca', 'Öğretim Elemanı', 'ogretim_elemani', 'Dersi Veren'],
    'mevcut': ['Dersin mevcudu', 'Mevcut', 'Öğrenci Sayısı', 'mevcut', 'Mevcudu', 'Sayı'],
    'sinif': ['Kaçıncı sınıf', 'Sınıf', 'sinif', 'SINIF', 'Kaçıncı Sınıf'],
}
OPTIONAL_COLUMNS = {
    'grup': ['Grup', 'grup', 'GRUP', 'Group'],
}


def match_column(df_columns, candidates):
    """DataFrame sütunları arasından eşleşen adayı bul."""
    for candidate in candidates:
        if candidate in df_columns:
            return candidate
    return None


def validate_and_normalize_dataframe(df):
    """
    Yüklenen DataFrame'i doğrular ve sütun adlarını standartlaştırır.
    
    Döndürür: (normalized_df, errors_list)
    - normalized_df: Standart sütun adlarıyla yeni DataFrame (veya None hata varsa)
    - errors_list: Hata mesajlarının listesi (boş ise sorun yok)
    """
    errors = []
    column_map = {}
    
    # Sütun boşluklarını temizle
    df.columns = [str(c).strip() for c in df.columns]
    
    # Zorunlu sütunları eşle
    for std_name, candidates in REQUIRED_COLUMNS.items():
        matched = match_column(df.columns, candidates)
        if matched:
            column_map[matched] = std_name
        else:
            tried = ", ".join(f'"{c}"' for c in candidates[:3])
            errors.append(f"'{std_name}' sütunu bulunamadı. Beklenen adlar: {tried}...")
    
    if errors:
        return None, errors
    
    # Opsiyonel sütunları eşle
    for std_name, candidates in OPTIONAL_COLUMNS.items():
        matched = match_column(df.columns, candidates)
        if matched:
            column_map[matched] = std_name
    
    # Yeniden adlandır
    df_norm = df.rename(columns=column_map).copy()
    
    # Boş satırları kaldır
    original_len = len(df_norm)
    df_norm = df_norm.dropna(subset=['ders_adi'], how='all')
    dropped = original_len - len(df_norm)
    if dropped > 0:
        logger.info(f"{dropped} boş satır atlandı.")
    
    if df_norm.empty:
        errors.append("Dosyada geçerli veri satırı bulunamadı.")
        return None, errors
    
    # --- Veri tipi ve değer doğrulamaları ---
    row_errors = []
    
    # Ders adı boş mu?
    empty_names = df_norm['ders_adi'].isna() | (df_norm['ders_adi'].astype(str).str.strip() == '')
    if empty_names.any():
        row_errors.append(f"Satır {list(df_norm[empty_names].index + 2)}: Ders adı boş.")
    
    # Öğrenci sayısı geçerli mi?
    try:
        df_norm['mevcut'] = pd.to_numeric(df_norm['mevcut'], errors='coerce')
    except Exception:
        pass
    
    invalid_mevcut = df_norm['mevcut'].isna() | (df_norm['mevcut'] <= 0)
    if invalid_mevcut.any():
        bad_rows = list(df_norm[invalid_mevcut].index + 2)
        row_errors.append(f"Satır {bad_rows}: Öğrenci sayısı geçersiz (pozitif tam sayı olmalı).")
    
    df_norm['mevcut'] = df_norm['mevcut'].fillna(1).astype(int)
    df_norm.loc[df_norm['mevcut'] <= 0, 'mevcut'] = 1
    
    # Sınıf seviyesi geçerli mi?
    try:
        df_norm['sinif'] = pd.to_numeric(df_norm['sinif'], errors='coerce')
    except Exception:
        pass
    
    invalid_sinif = df_norm['sinif'].isna() | (~df_norm['sinif'].isin([1, 2, 3, 4]))
    if invalid_sinif.any():
        bad_rows = list(df_norm[invalid_sinif].index + 2)
        row_errors.append(f"Satır {bad_rows}: Sınıf seviyesi geçersiz (1-4 arası olmalı).")
    
    df_norm['sinif'] = df_norm['sinif'].fillna(1).astype(int).clip(1, 4)
    
    # Öğretim elemanı boş olanları işaretle (uyarı, hata değil)
    empty_instructor = df_norm['ogretim_elemani'].isna() | (df_norm['ogretim_elemani'].astype(str).str.strip() == '')
    if empty_instructor.any():
        count = empty_instructor.sum()
        logger.warning(f"{count} satırda öğretim elemanı bilgisi eksik.")
        df_norm.loc[empty_instructor, 'ogretim_elemani'] = 'Belirtilmemiş'
    
    # Grup sütunu yoksa ekle
    if 'grup' not in df_norm.columns:
        df_norm['grup'] = ''
    else:
        df_norm['grup'] = df_norm['grup'].fillna('').astype(str)
        df_norm['grup'] = df_norm['grup'].apply(lambda x: '' if x.lower() == 'nan' else x.strip())
    
    # Standart sütun adlarını orijinal isimlere geri dönüştür (prepare_tasks uyumu)
    reverse_map = {
        'ders_adi': 'Dersin adı',
        'ogretim_elemani': 'Dersi veren öğretim elemanı',
        'mevcut': 'Dersin mevcudu',
        'sinif': 'Kaçıncı sınıf',
        'grup': 'Grup',
    }
    df_final = df_norm.rename(columns=reverse_map)
    
    if row_errors:
        return df_final, row_errors  # Uyarılarla birlikte döndür (devam edilebilir)
    
    return df_final, []


def validate_manual_exam_input(course_name, instructor, std_count, date_obj, time_str):
    """
    Manuel sınav ekleme girdilerini doğrular.
    Döndürür: (is_valid, error_message)
    """
    if not course_name or not course_name.strip():
        return False, "Ders adı boş olamaz."
    
    if std_count is None or std_count <= 0:
        return False, "Öğrenci sayısı 0'dan büyük olmalı."
    
    if std_count > sum(ROOM_DB.values()):
        total_cap = sum(ROOM_DB.values())
        return False, f"Öğrenci sayısı ({std_count}) toplam salon kapasitesini ({total_cap}) aşıyor."
    
    if time_str not in VALID_TIME_SLOTS:
        return False, f"Geçersiz saat: {time_str}. Geçerli saatler: {', '.join(VALID_TIME_SLOTS)}"
    
    if date_obj is None:
        return False, "Tarih seçilmedi."
    
    # Aynı ders adıyla daha önce sabitlenmiş mi?
    for exam in st.session_state.exams:
        if exam.get('is_fixed') and exam['course'].strip().lower() == course_name.strip().lower():
            existing_date = exam['date'].strftime('%d.%m.%Y')
            return False, f"'{course_name}' zaten {existing_date} tarihinde sabitlenmiş."
    
    return True, ""


def validate_date_range(start_date, end_date):
    """
    Tarih aralığını doğrular.
    Döndürür: (is_valid, error_message, filtered_dates)
    """
    if start_date is None or end_date is None:
        return False, "Başlangıç ve bitiş tarihleri seçilmeli.", []
    
    if start_date > end_date:
        return False, "Başlangıç tarihi bitiş tarihinden sonra olamaz.", []
    
    delta = (end_date - start_date).days
    if delta > 30:
        return False, f"Tarih aralığı çok geniş ({delta} gün). Maksimum 30 gün desteklenir.", []
    
    # Hafta içi günlerini filtrele (opsiyonel uyarı)
    dates = []
    weekend_count = 0
    curr = start_date
    while curr <= end_date:
        dates.append(curr)
        if curr.weekday() >= 5:  # Cumartesi=5, Pazar=6
            weekend_count += 1
        curr += timedelta(days=1)
    
    warning = ""
    if weekend_count > 0:
        warning = f"Seçilen aralıkta {weekend_count} hafta sonu günü var. Hafta sonu günleri yalnızca hafta içi slotlar yetersiz kaldığında kullanılacaktır."
    
    if not dates:
        return False, "Tarih aralığı boş.", []
    
    return True, warning, dates

# --- YAPILANDIRMA ---
st.set_page_config(page_title="Akıllı Sınav Planlayıcı (Yönetim Modu)", layout="wide", page_icon="🛠️")

# 1. KISITLI SAATLER
VALID_TIME_SLOTS = ["09:00", "11:00", "13:30", "15:30", "17:00"]
TIME_SLOT_INDEX = {t: i for i, t in enumerate(VALID_TIME_SLOTS)}

CLASS_LEVELS = ["I. SINIF", "II. SINIF", "III. SINIF", "IV. SINIF"]
CLASS_MAPPING = {1: "I. SINIF", 2: "II. SINIF", 3: "III. SINIF", 4: "IV. SINIF"}
CLASS_NEIGHBORS = {
    "I. SINIF": ["II. SINIF"],
    "II. SINIF": ["I. SINIF", "III. SINIF"],
    "III. SINIF": ["II. SINIF", "IV. SINIF"],
    "IV. SINIF": ["III. SINIF"]
}

# 2. KISITLI ODALAR
ROOM_DB = {
    "CA11 (Amfi)": 54, "CA21 (Amfi)": 52, "C205": 28, 
    "C101": 26, "C102": 26, "C104": 26, "C105": 26
}

# 3. KISITLI GÖZETMENLER
FIXED_INVIGILATOR_COLUMNS = [
    "Arş. Gör. Yunus SERT", "Arş. Gör. Gökhan ŞAHİN", "Arş. Gör. Aybüke ÜNLÜ",
    "Arş. Gör. Halil Kağan KARPUZ", "Arş. Gör. Merve CÖMERT"
]

# SESSION STATE
if 'exams' not in st.session_state: st.session_state.exams = []
if 'invigilators' not in st.session_state: st.session_state.invigilators = {n: 0 for n in FIXED_INVIGILATOR_COLUMNS}
if 'overflow_exams' not in st.session_state: st.session_state.overflow_exams = []
if 'confirm_clear' not in st.session_state: st.session_state.confirm_clear = False
if 'last_validation_warnings' not in st.session_state: st.session_state.last_validation_warnings = []

# --- YARDIMCI SORGULAR ---

def recalculate_invigilator_loads():
    """
    Silme veya değiştirme işleminden sonra gözetmen yüklerini
    mevcut sınav listesine bakarak sıfırdan hesaplar.
    """
    # Sıfırla
    new_loads = {n: 0 for n in FIXED_INVIGILATOR_COLUMNS}
    
    # Mevcut sınavları gez
    for ex in st.session_state.exams:
        for people_list in ex['invigilator_map'].values():
            for p in people_list:
                if p in new_loads:
                    new_loads[p] += 1
    
    st.session_state.invigilators = new_loads

def get_exams_on_date(date_obj):
    return [e for e in st.session_state.exams if e['date'] == date_obj]

def is_time_slot_totally_occupied(date_obj, time_str, exclude_exam_id=None):
    for exam in st.session_state.exams:
        # Eğer kendi kendimizi kontrol ediyorsak (güncelleme sırasında), bu sınavı yoksay
        if exclude_exam_id and exam['id'] == exclude_exam_id:
            continue
        if exam['date'] == date_obj and exam['time_str'] == time_str:
            return True
    return False

def is_room_booked(date_obj, time_str, excluded_rooms=None, exclude_exam_id=None):
    if excluded_rooms is None:
        excluded_rooms = []
    booked = []
    for exam in st.session_state.exams:
        if exclude_exam_id and exam['id'] == exclude_exam_id:
            continue
        if exam['date'] == date_obj and exam['time_str'] == time_str:
            booked.extend(exam['rooms'])
    booked.extend(excluded_rooms)
    return list(set(booked))

def get_required_invigilator_count(room_name):
    if "CA11" in room_name: return 1
    elif "Amfi" in room_name or "CA21" in room_name: return 2
    else: return 1

def distribute_students(total_std, room_list):
    dist = {}
    rem = total_std
    for room in room_list:
        cap = ROOM_DB[room]
        take = min(rem, cap)
        dist[room] = take
        rem -= take
    for r in room_list:
        if r not in dist: dist[r] = 0
    return dist

# --- PUANLAMA (GELİŞMİŞ) ---

def calculate_slot_penalty(task_type, std_count, c_lvl, d, ts, 
                           instructor_name="", placed_exams=None):
    """
    Gelişmiş penalty fonksiyonu.
    placed_exams: Planlama sırasında geçici olarak yerleştirilmiş sınavlar listesi.
                  None ise sadece session_state.exams'e bakar (geriye uyumluluk).
    
    Penalty bileşenleri:
      - HARD (inf): Aynı sınıf+aynı slot, oda yok, aynı hoca aynı slot
      - 50000: Kapasite yetersiz
      - 5000:  Aynı sınıf ardışık slot (öğrenciler dinlenemez)
      - 4000:  Komşu sınıf ardışık slot
      - 3000:  Aynı hoca ardışık slot
      - 2000:  Aynı sınıf 2 slot mesafe
      - 1500:  Gün yoğunluğu cezası (günde 4+ sınav)
      - 1000:  Aynı sınıf aynı gün (base) / aynı hoca 2 slot mesafe
      - 800:   Gözetmen yük dengesizliği
      - 500:   Aynı sınıf 3+ slot mesafe
      - 200:   Oda israf cezası (kapasite >> öğrenci)
    """
    # Planlama sırasında hem session_state hem geçici yerleşimleri kullan
    all_exams = list(st.session_state.exams)
    if placed_exams:
        all_exams = all_exams + placed_exams
    
    # --- HARD KISITLAR ---
    for exam in all_exams:
        if exam['date'] == d and exam['time_str'] == ts and exam['class_level'] == c_lvl:
            return float('inf'), [], 0
    
    # Oda müsaitliği
    busy_rooms = []
    for exam in all_exams:
        if exam['date'] == d and exam['time_str'] == ts:
            busy_rooms.extend(exam['rooms'])
    busy_rooms = list(set(busy_rooms))
    
    rms, cap = auto_assign_rooms_optimized(std_count, busy_rooms)
    if not rms:
        return float('inf'), [], 0
    
    # Aynı hoca aynı slotta
    if instructor_name:
        for exam in all_exams:
            if exam['date'] == d and exam['time_str'] == ts:
                if exam.get('instructor', '') == instructor_name:
                    return float('inf'), [], 0
    
    penalty = 0

    # --- SOFT KISITLAR ---
    current_ts_idx = TIME_SLOT_INDEX[ts]
    todays_exams = [e for e in all_exams if e['date'] == d]

    # 0) Hafta sonu cezası — hafta içi slotlar önceliklidir
    if d.weekday() >= 5:  # Cumartesi=5, Pazar=6
        penalty += 10000

    # 0b) Aynı slotta birden fazla sınav cezası — slotlar yayılmalı
    same_slot_exams = [e for e in all_exams if e['date'] == d and e['time_str'] == ts]
    if same_slot_exams:
        penalty += 7000 * len(same_slot_exams)

    # 1) Kapasite yetersizliği
    if cap < std_count:
        penalty += 50000
    
    # 2) Aynı sınıf aynı gün — mesafeye göre artan ceza
    same_class_exams = [e for e in todays_exams if e['class_level'] == c_lvl]
    if same_class_exams:
        penalty += 1000
        for e in same_class_exams:
            existing_ts_idx = TIME_SLOT_INDEX[e['time_str']]
            distance = abs(current_ts_idx - existing_ts_idx)
            if distance == 0:
                return float('inf'), [], 0
            elif distance == 1:
                penalty += 20000
            elif distance == 2:
                penalty += 2000
            elif distance >= 3:
                penalty += 500
    
    # 3) Komşu sınıf ardışık slot cezası
    neighbor_levels = CLASS_NEIGHBORS.get(c_lvl, [])
    adjacent_slots = []
    if current_ts_idx > 0:
        adjacent_slots.append(current_ts_idx - 1)
    if current_ts_idx < len(VALID_TIME_SLOTS) - 1:
        adjacent_slots.append(current_ts_idx + 1)
    
    for neighbor in neighbor_levels:
        for exam in todays_exams:
            if exam['class_level'] == neighbor:
                ex_idx = TIME_SLOT_INDEX[exam['time_str']]
                if ex_idx in adjacent_slots:
                    penalty += 4000
    
    # 4) Aynı hoca aynı gün — ardışık slot cezası
    if instructor_name:
        for exam in todays_exams:
            if exam.get('instructor', '') == instructor_name:
                ex_idx = TIME_SLOT_INDEX[exam['time_str']]
                distance = abs(current_ts_idx - ex_idx)
                if distance == 1:
                    penalty += 3000
                elif distance == 2:
                    penalty += 1000
    
    # 5) Gün yoğunluğu cezası — yayılmayı teşvik et
    day_exam_count = len(todays_exams)
    if day_exam_count >= 4:
        penalty += 1500 * (day_exam_count - 3)
    
    # 6) Oda israf cezası
    if cap > 0:
        waste_ratio = (cap - std_count) / cap
        if waste_ratio > 0.4:
            penalty += int(200 * waste_ratio)
    
    # 7) Gözetmen yük dengesizliği
    if st.session_state.invigilators:
        loads = list(st.session_state.invigilators.values())
        if loads:
            load_spread = max(loads) - min(loads)
            if load_spread > 2:
                penalty += 800 * (load_spread - 2)
    
    return penalty, rms, cap

# --- GÖZETMEN ATAMA ---
def assign_invigilators_smart(room_list, date, time_str, currently_assigned_in_batch=None, exclude_exam_id=None):
    if currently_assigned_in_batch is None:
        currently_assigned_in_batch = []
    
    assignments = {} 
    assigned_people_this_session = []
    
    busy_people = set(currently_assigned_in_batch)
    for exam in st.session_state.exams:
        if exclude_exam_id and exam['id'] == exclude_exam_id:
            continue
            
        if exam['date'] == date and exam['time_str'] == time_str:
            for people in exam['invigilator_map'].values():
                busy_people.update(people)
    
    available_staff = [p for p in FIXED_INVIGILATOR_COLUMNS if p not in busy_people]
    available_staff.sort(key=lambda x: st.session_state.invigilators.get(x, 0))
    
    extra_counter = 0
    all_assigned_now = list(busy_people)
    for exam in st.session_state.exams:
        if exclude_exam_id and exam['id'] == exclude_exam_id:
            continue
        if exam['date'] == date and exam['time_str'] == time_str:
             for ppl in exam['invigilator_map'].values():
                 for p in ppl:
                     if "İlave Gözetmen" in p:
                         try:
                             num = int(p.split()[-1])
                             if num > extra_counter:
                                 extra_counter = num
                         except (ValueError, IndexError):
                             logger.warning(f"Gözetmen adı parse edilemedi: '{p}'")
    for p in all_assigned_now:
        if "İlave Gözetmen" in p:
            try:
                num = int(p.split()[-1])
                if num > extra_counter:
                    extra_counter = num
            except (ValueError, IndexError):
                logger.warning(f"Gözetmen adı parse edilemedi: '{p}'")

    for room in room_list:
        needed = get_required_invigilator_count(room)
        room_crew = []
        for _ in range(needed):
            if available_staff:
                person = available_staff.pop(0)
                room_crew.append(person)
                assigned_people_this_session.append(person)
            else:
                extra_counter += 1
                person = f"İlave Gözetmen {extra_counter}"
                room_crew.append(person)
                assigned_people_this_session.append(person)
        assignments[room] = room_crew
    return assignments, assigned_people_this_session

# --- ODA SEÇİMİ (BEST-FIT) ---
def auto_assign_rooms_optimized(student_count, busy_rooms):
    """
    Best-fit oda ataması: Minimum israfla yeterli kapasiteyi sağlayan
    en az odalı kombinasyonu seçer.
    
    Strateji:
    1) Tek oda yetiyorsa → kapasitesi en yakın olanı seç (waste minimize)
    2) Tek oda yetmiyorsa → tüm 2'li kombinasyonları dene, en az israflı olanı seç
    3) 2'li de yetmiyorsa → greedy ile devam et
    """
    from itertools import combinations
    
    available = {k: v for k, v in ROOM_DB.items() if k not in busy_rooms}
    if not available:
        return [], 0
    
    # --- TEK ODA YETERLİ Mİ? ---
    single_candidates = [(name, cap) for name, cap in available.items() if cap >= student_count]
    if single_candidates:
        # En az israf eden tek odayı seç
        best = min(single_candidates, key=lambda x: x[1] - student_count)
        return [best[0]], best[1]
    
    # --- 2'Lİ KOMBİNASYON ---
    if len(available) >= 2:
        best_pair = None
        best_pair_waste = float('inf')
        best_pair_cap = 0
        
        for combo in combinations(available.items(), 2):
            total_cap = sum(c for _, c in combo)
            if total_cap >= student_count:
                waste = total_cap - student_count
                if waste < best_pair_waste:
                    best_pair_waste = waste
                    best_pair = [name for name, _ in combo]
                    best_pair_cap = total_cap
        
        if best_pair:
            return best_pair, best_pair_cap
    
    # --- 3'LÜ VE ÜSTÜ: GREEDY (en büyükten başla) ---
    sorted_rooms = sorted(available.items(), key=lambda x: x[1], reverse=True)
    selected = []
    total_cap = 0
    remaining = student_count
    
    for name, cap in sorted_rooms:
        if remaining <= 0:
            break
        selected.append(name)
        total_cap += cap
        remaining -= cap
    
    return selected, total_cap

# --- MANUEL EKLEME ---
def add_manual_fixed_exam(course_name, instructor, std_count, c_level_str, date_obj, time_str):
    # Girdi doğrulama
    is_valid, err = validate_manual_exam_input(course_name, instructor, std_count, date_obj, time_str)
    if not is_valid:
        return False, err
    
    # Whitespace temizliği
    course_name = course_name.strip()
    instructor = instructor.strip() if instructor else "Belirtilmemiş"
    
    busy_rooms = is_room_booked(date_obj, time_str)
    rms, cap = auto_assign_rooms_optimized(std_count, busy_rooms)
    
    if not rms: return False, "O saatte hiç boş oda yok!"
    
    dist = distribute_students(std_count, rms)
    assign, people = assign_invigilators_smart(rms, date_obj, time_str)
    
    warning_msg = ""
    if cap < std_count:
        diff = std_count - cap
        warning_msg = f"⚠️ YETERSİZ: -{diff}"
        st.session_state.overflow_exams.append(f"[SABİT] {course_name} ({date_obj.strftime('%d.%m')} {time_str}) - Eksik: {diff}")
    
    for p in people:
        if p in st.session_state.invigilators: st.session_state.invigilators[p] += 1
        
    st.session_state.exams.append({
        "id": uuid.uuid4(),
        "class_level": c_level_str,
        "course": course_name,
        "instructor": instructor,
        "date": date_obj,
        "time_str": time_str,
        "student_count": std_count,
        "rooms": rms,
        "invigilator_map": assign,
        "student_dist": dist,
        "warning": warning_msg,
        "is_elective": False,
        "group_id": None,
        "is_fixed": True
    })
    return True, "Başarıyla eklendi."

# --- BULK PLANLAMA (CSP + BACKTRACKING) ---

def prepare_tasks(df):
    tasks = []
    if 'Grup' not in df.columns:
        df['Grup'] = [str(uuid.uuid4()) for _ in range(len(df))]
    else:
        df['Grup'] = df['Grup'].fillna('').astype(str)
        df['Grup'] = df['Grup'].apply(lambda x: str(uuid.uuid4()) if x == '' or x.lower() == 'nan' else x)

    df['is_alpha'] = df['Grup'].apply(lambda x: len(x) < 5 and x[0].isalpha() if len(x) > 0 else False)
    
    df_num = df[~df['is_alpha']]
    grp = df_num.groupby('Grup').agg({
        'Dersin adı': lambda x: " / ".join(x.unique()),
        'Dersi veren öğretim elemanı': lambda x: ", ".join(x.unique()),
        'Dersin mevcudu': 'sum', 'Kaçıncı sınıf': 'max'
    }).reset_index()
    for _, r in grp.iterrows():
        tasks.append({'type': 'merged', 'data': r})
    
    df_alpha = df[df['is_alpha']]
    for gname, gdata in df_alpha.groupby('Grup'):
        tasks.append({
            'type': 'batch', 'group_id': gname,
            'items': [r for _, r in gdata.iterrows()],
            'class_level': gdata['Kaçıncı sınıf'].max()
        })
    return tasks


def sort_tasks_mrv(tasks, dates):
    """
    MRV (Minimum Remaining Values) sıralaması:
    En kısıtlı sınavlar önce yerleştirilir.
    
    Kısıtlılık skoru (düşük = daha kısıtlı = önce yerleşir):
      - Yüksek öğrenci sayısı → az oda seçeneği
      - batch tipi → aynı slotta birden fazla oda gerektirir
      - Toplam müsait slot sayısı
    """
    scored = []
    total_slots = len(dates) * len(VALID_TIME_SLOTS)
    total_capacity = sum(ROOM_DB.values())  # 238
    
    for task in tasks:
        if task['type'] == 'merged':
            std = int(task['data']['Dersin mevcudu'])
            name = task['data']['Dersin adı']
        else:
            std = sum(int(item['Dersin mevcudu']) for item in task['items'])
            name = f"Grup {task['group_id']}"
        
        # Kapasite kısıtlılığı: öğrenci/toplam_kapasite oranı
        capacity_pressure = std / total_capacity if total_capacity > 0 else 0
        
        # batch sınavları daha kısıtlı (birden fazla oda gerektirir aynı slotta)
        batch_penalty = 2.0 if task['type'] == 'batch' else 0.0
        
        # Büyük sınavlar daha kısıtlı
        size_penalty = std / 30.0  # normalize
        
        # MRV skoru: düşük = önce yerleşir
        mrv_score = -(capacity_pressure * 10 + batch_penalty + size_penalty)
        
        scored.append((mrv_score, name, task))
    
    # En kısıtlı (en düşük skor) önce
    scored.sort(key=lambda x: x[0])
    return [item[2] for item in scored]


def evaluate_task_at_slot(task, d, ts, placed_exams):
    """
    Bir task'ın belirli bir slotta ne kadar iyi olduğunu değerlendir.
    Döndürür: (penalty, slot_info) veya (inf, None) eğer yerleşemez.
    """
    if task['type'] == 'merged':
        row = task['data']
        std = int(row['Dersin mevcudu'])
        c_lvl_raw = row['Kaçıncı sınıf']
        c_lvl = CLASS_MAPPING.get(int(c_lvl_raw), "I. SINIF")
        instructor = row.get('Dersi veren öğretim elemanı', '')
        
        score, rms, cap = calculate_slot_penalty(
            'merged', std, c_lvl, d, ts,
            instructor_name=instructor,
            placed_exams=placed_exams
        )
        
        if score == float('inf'):
            return float('inf'), None
        
        return score, {
            'type': 'merged', 'date': d, 'time_str': ts,
            'rooms': rms, 'cap': cap, 'c_lvl': c_lvl,
            'std': std, 'row': row
        }
    else:
        # batch: tüm öğelerin aynı slota sığıp sığmadığını kontrol et
        c_lvl_raw = task['class_level']
        c_lvl = CLASS_MAPPING.get(int(c_lvl_raw), "I. SINIF")
        
        # Önce sınıf seviyesi çakışması kontrolü (tüm batch için ortak)
        all_exams = list(st.session_state.exams) + (placed_exams or [])
        for exam in all_exams:
            if exam['date'] == d and exam['time_str'] == ts and exam['class_level'] == c_lvl:
                return float('inf'), None
        
        # Her bir item için oda bul
        temp_busy = []
        for exam in all_exams:
            if exam['date'] == d and exam['time_str'] == ts:
                temp_busy.extend(exam['rooms'])
        temp_busy = list(set(temp_busy))
        
        item_solutions = []
        total_score = 0
        
        for item in task['items']:
            std = int(item['Dersin mevcudu'])
            rms, cap = auto_assign_rooms_optimized(std, temp_busy)
            if not rms:
                return float('inf'), None
            
            temp_busy.extend(rms)
            
            if cap < std:
                total_score += 50000
            
            item_solutions.append({
                'item': item, 'rooms': rms, 'cap': cap, 'std': std
            })
        
        # Base penalty (sınıf seviyesi kısıtları)
        max_std = max(int(item['Dersin mevcudu']) for item in task['items'])
        base_score, _, _ = calculate_slot_penalty(
            'batch', max_std, c_lvl, d, ts,
            placed_exams=placed_exams
        )
        if base_score == float('inf'):
            return float('inf'), None
        
        # base_score zaten inf dönmüş olabilir, tekrar kontrol
        total_score += base_score
        
        return total_score, {
            'type': 'batch', 'date': d, 'time_str': ts,
            'c_lvl': c_lvl, 'item_solutions': item_solutions,
            'group_id': task['group_id']
        }


def forward_check(remaining_tasks, placed_exams, dates):
    """
    Forward checking: Kalan sınavlardan herhangi birinin
    hiçbir slota yerleşemez durumda olup olmadığını kontrol et.
    True = devam edilebilir, False = bu yol çıkmaz.
    """
    for task in remaining_tasks:
        has_valid_slot = False
        
        if task['type'] == 'merged':
            std = int(task['data']['Dersin mevcudu'])
            c_lvl_raw = task['data']['Kaçıncı sınıf']
        else:
            std = sum(int(item['Dersin mevcudu']) for item in task['items'])
            c_lvl_raw = task['class_level']
        
        c_lvl = CLASS_MAPPING.get(int(c_lvl_raw), "I. SINIF")
        
        for d in dates:
            for ts in VALID_TIME_SLOTS:
                # Hızlı kontrol: bu slotta aynı sınıf var mı?
                all_exams = list(st.session_state.exams) + (placed_exams or [])
                conflict = False
                busy_rooms = []
                for exam in all_exams:
                    if exam['date'] == d and exam['time_str'] == ts:
                        if exam['class_level'] == c_lvl:
                            conflict = True
                            break
                        busy_rooms.extend(exam['rooms'])
                
                if conflict:
                    continue
                
                # Oda var mı?
                rms, cap = auto_assign_rooms_optimized(std, list(set(busy_rooms)))
                if rms:
                    has_valid_slot = True
                    break
            if has_valid_slot:
                break
        
        if not has_valid_slot:
            return False
    
    return True


def bulk_schedule_exams(df_raw, start_date, end_date):
    """
    CSP tabanlı sınav planlayıcı:
    1. MRV ile sınavları kısıtlılığa göre sırala
    2. Her sınav için tüm slotları değerlendir
    3. En iyi K slotu dene (beam search)
    4. Forward checking ile çıkmaz yolları kes
    5. Backtracking ile geri dön gerekirse
    """
    fixed_exams = [e for e in st.session_state.exams if e.get('is_fixed', False)]
    st.session_state.exams = fixed_exams
    recalculate_invigilator_loads()
    st.session_state.overflow_exams = []
    
    tasks = prepare_tasks(df_raw)
    
    # Tarih listesi
    dates = []
    curr = start_date
    while curr <= end_date:
        dates.append(curr)
        curr += timedelta(days=1)
    if not dates:
        return 0, []

    # Hafta içi (Pazartesi-Cuma) ve hafta sonu (Cumartesi-Pazar) ayrımı
    weekday_dates = [d for d in dates if d.weekday() < 5]   # 0=Pzt, 4=Cum
    weekend_dates = [d for d in dates if d.weekday() >= 5]  # 5=Cmt, 6=Paz
    
    # Sabit sınavlarla çakışanları çıkar
    filtered_tasks = []
    for task in tasks:
        t_name = task['data']['Dersin adı'] if task['type'] == 'merged' else f"Grup {task['group_id']}"
        is_already = False
        for fe in fixed_exams:
            if t_name in fe['course']:
                is_already = True
                break
        if not is_already:
            filtered_tasks.append(task)
    
    # MRV sıralaması
    sorted_tasks = sort_tasks_mrv(filtered_tasks, dates)
    
    # --- CSP SOLVER (Beam Search + Forward Checking) ---
    BEAM_WIDTH = 3  # Her adımda en iyi K alternatifi dene
    MAX_BACKTRACK = 50  # Maksimum geri dönüş sayısı
    
    placed_exams = []  # Geçici yerleşim listesi (session_state'e henüz yazılmaz)
    unscheduled = []
    backtrack_count = 0
    
    def solve(task_idx, placed):
        """
        Recursive CSP solver.
        task_idx: Şu an yerleştirilecek task'ın indeksi
        placed: Şu ana kadar geçici olarak yerleştirilmiş sınavlar
        Döndürür: (success, placed_list)
        """
        nonlocal backtrack_count
        
        if task_idx >= len(sorted_tasks):
            return True, placed
        
        task = sorted_tasks[task_idx]
        
        # Bu task için slotları skorla — önce hafta içi, yetmezse hafta sonu
        slot_options = []
        for d in weekday_dates:
            for ts in VALID_TIME_SLOTS:
                score, info = evaluate_task_at_slot(task, d, ts, placed)
                if score != float('inf'):
                    slot_options.append((score, info))

        if not slot_options:
            # Hafta içi slotlarda uygun yer yok, hafta sonuna bak
            for d in weekend_dates:
                for ts in VALID_TIME_SLOTS:
                    score, info = evaluate_task_at_slot(task, d, ts, placed)
                    if score != float('inf'):
                        slot_options.append((score, info))
        
        if not slot_options:
            return False, placed
        
        # En iyi BEAM_WIDTH kadar alternatifi dene
        slot_options.sort(key=lambda x: x[0])
        candidates = slot_options[:BEAM_WIDTH]
        
        for score, info in candidates:
            # Bu slota yerleştir (geçici)
            new_placed = placed.copy()
            temp_exams = create_temp_exams(task, info)
            new_placed.extend(temp_exams)
            
            # Forward checking: kalan sınavlar hâlâ yerleşebilir mi?
            remaining = sorted_tasks[task_idx + 1:]
            if remaining and backtrack_count < MAX_BACKTRACK:
                if not forward_check(remaining, new_placed, dates):
                    backtrack_count += 1
                    continue  # Bu yol çıkmaz, sonrakini dene
            
            # Sonraki sınavı yerleştirmeyi dene
            success, result = solve(task_idx + 1, new_placed)
            if success:
                return True, result
            
            backtrack_count += 1
            if backtrack_count >= MAX_BACKTRACK:
                break  # Çok fazla backtrack, greedy'e düş
        
        # Backtrack limiti aşıldıysa, en iyi skoru greedy olarak kullan
        if slot_options:
            best_score, best_info = slot_options[0]
            new_placed = placed.copy()
            temp_exams = create_temp_exams(task, best_info)
            new_placed.extend(temp_exams)
            return solve(task_idx + 1, new_placed)
        
        return False, placed
    
    # Solver'ı çalıştır
    success, final_placed = solve(0, [])
    
    # Sonuçları session_state'e yaz
    count = 0
    for exam_data in final_placed:
        # Gözetmen ata (artık kesinleşmiş slotlara)
        assign, people = assign_invigilators_smart(
            exam_data['rooms'], exam_data['date'], exam_data['time_str']
        )
        
        for p in people:
            if p in st.session_state.invigilators:
                st.session_state.invigilators[p] += 1
        
        exam_data['invigilator_map'] = assign
        
        # Internal field'ı temizle
        is_first = exam_data.pop('_is_first_in_group', True)
        
        st.session_state.exams.append(exam_data)
        
        if is_first:
            count += 1
    
    # Yerleşemeyenleri bul
    placed_names = set()
    for e in final_placed:
        placed_names.add(e['course'])
    
    for task in sorted_tasks:
        if task['type'] == 'merged':
            name = task['data']['Dersin adı']
        else:
            name = f"Grup {task['group_id']}"
        
        # batch grubu veya merged ismi placed'da var mı kontrol et
        found = False
        if task['type'] == 'batch':
            for item in task['items']:
                if item['Dersin adı'] in placed_names:
                    found = True
                    break
        else:
            if name in placed_names:
                found = True
        
        if not found:
            unscheduled.append(name)
    
    return count, unscheduled


def create_temp_exams(task, slot_info):
    """
    Slot bilgisinden geçici sınav kayıtları oluştur.
    Bunlar henüz session_state'e yazılmaz, sadece planlama sırasında kullanılır.
    """
    temp_exams = []
    
    if slot_info['type'] == 'merged':
        row = slot_info['row']
        std = slot_info['std']
        dist = distribute_students(std, slot_info['rooms'])
        
        warn = ""
        if slot_info['cap'] < std:
            diff = std - slot_info['cap']
            warn = f"⚠️ YETERSİZ: -{diff}"
            st.session_state.overflow_exams.append(
                f"{row['Dersin adı']} ({slot_info['date'].strftime('%d.%m')} {slot_info['time_str']}) - Eksik: {diff}"
            )
        
        temp_exams.append({
            "id": uuid.uuid4(),
            "class_level": slot_info['c_lvl'],
            "course": row['Dersin adı'],
            "instructor": row['Dersi veren öğretim elemanı'],
            "date": slot_info['date'],
            "time_str": slot_info['time_str'],
            "student_count": std,
            "rooms": slot_info['rooms'],
            "invigilator_map": {},  # Daha sonra atanacak
            "student_dist": dist,
            "warning": warn,
            "is_elective": False,
            "group_id": None,
            "is_fixed": False,
            "_is_first_in_group": True
        })
    
    else:  # batch
        for i, sol in enumerate(slot_info['item_solutions']):
            item = sol['item']
            std = sol['std']
            dist = distribute_students(std, sol['rooms'])
            
            warn = ""
            if sol['cap'] < std:
                diff = std - sol['cap']
                warn = f"⚠️ YETERSİZ: -{diff}"
                st.session_state.overflow_exams.append(
                    f"{item['Dersin adı']} ({slot_info['date'].strftime('%d.%m')} {slot_info['time_str']}) - Eksik: {diff}"
                )
            
            c_lvl = CLASS_MAPPING.get(int(item['Kaçıncı sınıf']), "I. SINIF")
            
            temp_exams.append({
                "id": uuid.uuid4(),
                "class_level": c_lvl,
                "course": item['Dersin adı'],
                "instructor": item['Dersi veren öğretim elemanı'],
                "date": slot_info['date'],
                "time_str": slot_info['time_str'],
                "student_count": std,
                "rooms": sol['rooms'],
                "invigilator_map": {},
                "student_dist": dist,
                "warning": warn,
                "is_elective": True,
                "group_id": slot_info['group_id'],
                "is_fixed": False,
                "_is_first_in_group": (i == 0)
            })
    
    return temp_exams

# --- EXCEL ---
def generate_excel_file():
    output = io.BytesIO()
    wb = pd.ExcelWriter(output, engine='xlsxwriter')
    df = pd.DataFrame(st.session_state.exams)
    
    if not df.empty:
        dates = sorted(df['date'].unique())
        days = {"Monday":"Pazartesi", "Tuesday":"Salı", "Wednesday":"Çarşamba", "Thursday":"Perşembe", "Friday":"Cuma", "Saturday":"Cumartesi", "Sunday":"Pazar"}
        
        # S1
        ws1 = wb.book.add_worksheet("Sınav Programı")
        fmt_head = wb.book.add_format({'bold':True, 'border':1, 'bg_color':'#E0E0E0', 'align':'center', 'valign':'vcenter', 'font_name':'Times New Roman'})
        fmt_date = wb.book.add_format({'bold':True, 'border':1, 'bg_color':'#F5F5F5', 'align':'center', 'valign':'vcenter', 'text_wrap':True, 'font_name':'Times New Roman'})
        fmt_norm = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'font_name':'Times New Roman'})
        fmt_fill = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'bg_color':'#F0F8FF', 'text_wrap':True, 'font_size':9, 'font_name':'Times New Roman'})
        fmt_fixed = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'bg_color':'#FFF9C4', 'text_wrap':True, 'font_size':9, 'font_name':'Times New Roman', 'bold':True})
        fmt_warn = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'bg_color':'#FFCDD2', 'text_wrap':True, 'font_size':9, 'font_name':'Times New Roman', 'bold': True, 'font_color': 'red'})
        
        headers = ["TARİH", "SAAT"] + CLASS_LEVELS
        ws1.set_column(0,0,15); ws1.set_column(1,1,10); ws1.set_column(2,5,35)
        for i,h in enumerate(headers): ws1.write(0,i,h,fmt_head)
        
        r=1
        for d in dates:
            d_str = d.strftime("%d.%m.%Y"); day = days.get(d.strftime("%A"))
            ws1.merge_range(r, 0, r+len(VALID_TIME_SLOTS)-1, 0, f"{d_str}\n{day}", fmt_date)
            for ts in VALID_TIME_SLOTS:
                ws1.write(r, 1, ts, fmt_head)
                slot = df[(df['date']==d) & (df['time_str']==ts)]
                for c, lvl in enumerate(CLASS_LEVELS):
                    exs = slot[slot['class_level']==lvl]
                    if not exs.empty:
                        txts = []
                        fmt_to_use = fmt_fill
                        for _, ex in exs.iterrows():
                            warn = ex.get('warning', '')
                            is_fix = ex.get('is_fixed', False)
                            if warn: fmt_to_use = fmt_warn
                            elif is_fix: fmt_to_use = fmt_fixed
                            rms = [f"{rm} ({ex['student_dist'].get(rm,0)})" for rm in ex['rooms']]
                            prefix = "🔒 " if is_fix else ""
                            txts.append(f"{prefix}{ex['course']} {warn}\n({ex['instructor']})\nSalon: {', '.join(rms)}")
                        ws1.write(r, c+2, "\n---\n".join(txts), fmt_to_use)
                    else: ws1.write(r, c+2, "", fmt_norm)
                ws1.set_row(r, 90)
                r+=1
        
        # S2: GÖZETMEN
        ws2 = wb.book.add_worksheet("Gözetmen Çizelgesi")
        fixed_invs = FIXED_INVIGILATOR_COLUMNS
        extra_headers = ["İlave Gözetmen 1", "İlave Gözetmen 2", "İlave Gözetmen 3", "İlave Gözetmen 4"]
        stats_headers = ["Gereken Toplam", "İlave İstenen"]
        main_headers = ["Sınav Tarihi", "Sınav Saati", "Dersin Adı", "Sayı", "Bölüm Sınav Sorumlusu", "Dersi Veren"]
        all_headers = main_headers + fixed_invs + extra_headers + stats_headers
        
        fmt_rot = wb.book.add_format({'bold':True, 'border':1, 'bg_color':'#E0E0E0', 'align':'center', 'valign':'bottom', 'rotation':90, 'font_name':'Times New Roman', 'text_wrap': True})
        fmt_main_head = wb.book.add_format({'bold':True, 'border':1, 'bg_color':'#E0E0E0', 'align':'center', 'valign':'vcenter', 'font_name':'Times New Roman', 'text_wrap': True})
        fmt_cell = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'font_name':'Times New Roman', 'text_wrap': True})
        fmt_inv_cell = wb.book.add_format({'border':1, 'align':'center', 'valign':'vcenter', 'font_name':'Times New Roman', 'text_wrap': True, 'font_size': 9, 'bg_color': '#E8F5E9'})
        
        ws2.set_column(0,0,12); ws2.set_column(1,1,8); ws2.set_column(2,2,40); ws2.set_column(3,3,8); ws2.set_column(4,5,20)
        s_inv = len(main_headers); e_inv = s_inv + len(fixed_invs) + len(extra_headers) - 1
        ws2.set_column(s_inv, e_inv, 4)
        ws2.set_column(e_inv+1, e_inv+2, 12)

        for i, h in enumerate(all_headers):
            if i>=len(main_headers) and i<len(all_headers)-2: ws2.write(0,i,h.replace("Arş. Gör.","").strip(), fmt_rot)
            else: ws2.write(0,i,h,fmt_main_head)
        ws2.set_row(0, 120)

        export_rows = []
        df_sorted = df.sort_values(by=['date', 'time_str'])
        for d in dates:
            for ts in VALID_TIME_SLOTS:
                slot_exams = df_sorted[(df_sorted['date'] == d) & (df_sorted['time_str'] == ts)]
                if slot_exams.empty: continue
                
                normals = slot_exams[slot_exams['is_elective'] == False]
                for _, row in normals.iterrows(): export_rows.append(row.to_dict())
                
                electives = slot_exams[slot_exams['is_elective'] == True]
                if not electives.empty:
                    unique_groups = electives['group_id'].unique()
                    for grp_id in unique_groups:
                        sub_group_df = electives[electives['group_id'] == grp_id]
                        course_list_str = "\n".join([f"- {c}" for c in sub_group_df['course'].unique()])
                        group_name_display = f"TEKNİK SEÇMELİ - GRUP {grp_id}\n{course_list_str}"
                        total_std = sub_group_df['student_count'].sum()
                        
                        combined_inv_map = {}; combined_dist = {}; combined_instructors = set()
                        for _, e_row in sub_group_df.iterrows():
                            combined_instructors.add(e_row['instructor'])
                            for r, cnt in e_row['student_dist'].items(): combined_dist[r] = combined_dist.get(r, 0) + cnt
                            for r, ppl in e_row['invigilator_map'].items():
                                if r not in combined_inv_map: combined_inv_map[r] = []
                                combined_inv_map[r].extend(ppl)
                                
                        export_rows.append({
                            "date": d, "time_str": ts, "course": group_name_display,
                            "instructor": "\n".join(combined_instructors), "student_count": total_std,
                            "invigilator_map": combined_inv_map, "student_dist": combined_dist,
                            "warning": "", "is_fixed": False
                        })

        r = 1; start_merge_row = 1
        for idx, row in enumerate(export_rows):
            d_str = row['date'].strftime("%d.%m.%Y") + "\n" + days.get(row['date'].strftime("%A"))
            ws2.write(r, 1, row['time_str'], fmt_cell)
            prefix = "🔒 " if row.get('is_fixed') else ""
            ws2.write(r, 2, prefix + row['course'], fmt_cell)
            ws2.write(r, 3, row['student_count'], fmt_cell)
            ws2.write(r, 4, "", fmt_cell)
            ws2.write(r, 5, row['instructor'], fmt_cell)
            
            assignment_text = {}; total_inv=0; extra_inv=0
            std_dist = row['student_dist']
            for rm, ppl in row['invigilator_map'].items():
                unique_ppl = list(set(ppl))
                txt = f"{rm}\n({std_dist.get(rm,0)})"
                for p in unique_ppl:
                    total_inv+=1
                    if "İlave" in p: extra_inv+=1
                    assignment_text[p] = assignment_text.get(p,"") + f"\n{txt}" if p in assignment_text else txt
            
            col_idx = len(main_headers)
            for inv in fixed_invs:
                ws2.write(r, col_idx, assignment_text.get(inv,""), fmt_inv_cell if inv in assignment_text else fmt_cell); col_idx+=1
            for ext in extra_headers:
                ws2.write(r, col_idx, assignment_text.get(ext,""), fmt_inv_cell if ext in assignment_text else fmt_cell); col_idx+=1
            ws2.write(r, col_idx, total_inv, fmt_cell); ws2.write(r, col_idx+1, extra_inv if extra_inv>0 else "-", fmt_cell)
            
            line_count = row['course'].count('\n') + 1
            ws2.set_row(r, max(45, line_count * 15))
            
            next_date = None
            if idx + 1 < len(export_rows):
                next_row = export_rows[idx+1]
                next_date = next_row['date'].strftime("%d.%m.%Y") + "\n" + days.get(next_row['date'].strftime("%A"))
            
            if d_str != next_date:
                if r > start_merge_row: ws2.merge_range(start_merge_row, 0, r, 0, d_str, fmt_cell)
                else: ws2.write(r, 0, d_str, fmt_cell)
                start_merge_row = r + 1
            r += 1
    wb.close()
    return output.getvalue()

# --- CSS ---
def get_css():
    return """
    <style>
        .custom-table-container { background-color: white !important; padding: 15px; border-radius: 8px; border: 1px solid #ddd; overflow-x: auto; }
        .custom-table { width: 100%; border-collapse: collapse; font-family: 'Times New Roman'; font-size: 12px; color: black !important; background-color: white !important; }
        .custom-table th { background-color: #e0e0e0 !important; color: black !important; border: 1px solid black !important; padding: 5px; text-align: center; }
        .custom-table td { border: 1px solid black !important; padding: 4px; text-align: center; color: black !important; }
        .filled-cell { background-color: #c8e6c9 !important; font-weight: bold; }
        .warning-cell { background-color: #ffcdd2 !important; border: 2px solid red !important; }
        .fixed-cell { background-color: #fff9c4 !important; border: 2px solid #fbc02d !important; }
        .course-box { background-color: #f0f8ff; border: 1px solid #999; padding: 3px; margin-bottom: 3px; }
    </style>
    """

# --- ARAYÜZ ---
st.title("🧠 Akıllı Sınav Planlayıcı (Yönetim Modu)")

with st.sidebar:
    with st.expander("🔒 Sabit Sınav Ekle", expanded=True):
        m_c = st.text_input("Ders Adı")
        m_i = st.text_input("Hoca")
        m_s = st.number_input("Öğrenci Sayısı", min_value=1, max_value=sum(ROOM_DB.values()), value=50)
        m_l = st.selectbox("Sınıf", CLASS_LEVELS)
        c1, c2 = st.columns(2)
        with c1:
            m_d = st.date_input("Tarih", datetime(2025, 11, 10))
        with c2:
            m_t = st.selectbox("Saat", VALID_TIME_SLOTS)
        if st.button("Ekle (Sabitle)"):
            if m_c:
                ok, msg = add_manual_fixed_exam(m_c, m_i, m_s, m_l, m_d, m_t)
                if ok:
                    st.success(msg)
                    logger.info(f"Sabit sınav eklendi: {m_c} ({m_d} {m_t})")
                    st.rerun()
                else:
                    st.error(msg)
            else:
                st.error("Ders adı boş olamaz.")

    st.markdown("---")
    st.header("Otomatik Planla")
    up = st.file_uploader("Excel/CSV", type=['xlsx', 'csv'])
    c1, c2 = st.columns(2)
    with c1:
        s_date = st.date_input("Başlangıç", datetime(2025, 11, 10))
    with c2:
        e_date = st.date_input("Bitiş", datetime(2025, 11, 16))
    
    if up and st.button("🚀 Planla"):
        # 1) Tarih aralığı doğrulama
        date_valid, date_msg, date_list = validate_date_range(s_date, e_date)
        if not date_valid:
            st.error(f"📅 {date_msg}")
        else:
            if date_msg:  # Uyarı varsa göster (hafta sonu vb.)
                st.warning(f"📅 {date_msg}")
            
            # 2) Dosya okuma
            try:
                if up.name.endswith('.csv'):
                    df = pd.read_csv(up)
                else:
                    df = pd.read_excel(up)
            except Exception as e:
                st.error(f"📄 Dosya okunamadı: {str(e)}")
                df = None
            
            if df is not None:
                # 3) Sütun eşleme ve veri doğrulama
                df_validated, validation_errors = validate_and_normalize_dataframe(df)
                
                if df_validated is None:
                    st.error("❌ Dosya doğrulanamadı:")
                    for err in validation_errors:
                        st.error(f"  • {err}")
                else:
                    # Uyarılar varsa göster ama devam et
                    if validation_errors:
                        st.warning(f"⚠️ {len(validation_errors)} uyarı bulundu (düzeltilerek devam edildi):")
                        for warn in validation_errors:
                            st.warning(f"  • {warn}")
                    
                    st.info(f"📊 {len(df_validated)} sınav, {len(date_list)} gün × {len(VALID_TIME_SLOTS)} slot = {len(date_list) * len(VALID_TIME_SLOTS)} müsait slot")
                    
                    # 4) Planlama
                    progress_bar = st.progress(0)
                    try:
                        cnt, uns = bulk_schedule_exams(df_validated, s_date, e_date)
                        progress_bar.progress(100)
                        
                        if cnt > 0:
                            st.success(f"✅ {cnt} sınav başarıyla yerleştirildi.")
                        
                        if uns:
                            st.error(f"❌ {len(uns)} sınav yerleştirilemedi:")
                            for u in uns:
                                st.error(f"  • {u}")
                        
                        logger.info(f"Planlama tamamlandı: {cnt} yerleşti, {len(uns)} başarısız")
                    except Exception as e:
                        progress_bar.empty()
                        st.error(f"💥 Planlama hatası: {str(e)}")
                        logger.error(f"Planlama hatası: {str(e)}", exc_info=True)
    
    st.markdown("---")
    
    # Tümünü Temizle — onay mekanizması
    if not st.session_state.confirm_clear:
        if st.button("🗑️ Tümünü Temizle"):
            if st.session_state.exams:
                st.session_state.confirm_clear = True
                st.rerun()
            else:
                st.info("Zaten temiz, silinecek sınav yok.")
    else:
        exam_count = len(st.session_state.exams)
        st.warning(f"⚠️ {exam_count} sınav silinecek. Emin misiniz?")
        col_yes, col_no = st.columns(2)
        with col_yes:
            if st.button("✅ Evet, Sil", type="primary"):
                st.session_state.exams = []
                st.session_state.invigilators = {n: 0 for n in FIXED_INVIGILATOR_COLUMNS}
                st.session_state.overflow_exams = []
                st.session_state.confirm_clear = False
                logger.info(f"{exam_count} sınav silindi.")
                st.rerun()
        with col_no:
            if st.button("❌ Vazgeç"):
                st.session_state.confirm_clear = False
                st.rerun()

if st.session_state.exams:
    if st.session_state.overflow_exams:
        st.error(f"⚠️ {len(st.session_state.overflow_exams)} sınavda kapasite uyarısı var.")

    st.markdown(get_css(), unsafe_allow_html=True)
    df_res = pd.DataFrame(st.session_state.exams)
    dates = sorted(df_res['date'].unique())
    tr = {"Monday":"Pazartesi","Tuesday":"Salı","Wednesday":"Çarşamba","Thursday":"Perşembe","Friday":"Cuma","Saturday":"Cumartesi","Sunday":"Pazar"}
    
    t1, t2, t3 = st.tabs(["Program", "Gözetmen", "🛠️ Yönetim"])
    
    with t1:
        h = "<div class='custom-table-container'><table class='custom-table'><thead><tr><th>GÜN</th><th>SAAT</th><th>I. SINIF</th><th>II. SINIF</th><th>III. SINIF</th><th>IV. SINIF</th></tr></thead><tbody>"
        for d in dates:
            d_s = d.strftime("%d.%m"); dy = tr.get(d.strftime("%A"))
            h += f"<tr><td rowspan='5'><b>{d_s}<br>{dy}</b></td>"
            for i, ts in enumerate(VALID_TIME_SLOTS):
                if i>0: h+="<tr>"
                h+=f"<td><b>{ts}</b></td>"
                slot = df_res[(df_res['date']==d)&(df_res['time_str']==ts)]
                for lvl in CLASS_LEVELS:
                    exs = slot[slot['class_level']==lvl]
                    c=""; css_class=""
                    for _,x in exs.iterrows():
                        warn = x.get('warning', ''); is_fix = x.get('is_fixed', False)
                        if warn: css_class="warning-cell"
                        elif is_fix: css_class="fixed-cell"
                        rms = [f"{r}({x['student_dist'].get(r,0)})" for r in x['rooms']]
                        pfix = "🔒 " if is_fix else ""
                        bg = '#fff9c4' if is_fix else ('#ffcdd2' if warn else '#f0f8ff')
                        c+=f"<div class='course-box' style='background-color:{bg}'><b>{pfix}{x['course']}</b> <span style='color:red;font-weight:bold'>{warn}</span><br>{','.join(rms)}</div>"
                    h+=f"<td class='{css_class}'>{c}</td>"
                h+="</tr>"
        st.markdown(h+"</tbody></table></div>", unsafe_allow_html=True)
        
    with t2:
        st.info("Tam liste Excel çıktısındadır.")
        st.dataframe(df_res[['date', 'time_str', 'course', 'is_fixed', 'is_elective']])
        
    with t3:
        st.header("Sınav Düzenle / Sil")
        
        # Seçim Listesi Oluştur
        exam_options = {}
        for ex in st.session_state.exams:
            label = f"{ex['course']} ({ex['date'].strftime('%d.%m')} {ex['time_str']}) {'[🔒]' if ex.get('is_fixed') else ''}"
            exam_options[label] = ex['id']
            
        selected_label = st.selectbox("Düzenlenecek Sınavı Seçin", options=list(exam_options.keys()))
        
        if selected_label:
            selected_id = exam_options[selected_label]
            # Seçilen sınavı bul
            selected_exam = next((e for e in st.session_state.exams if e['id'] == selected_id), None)
            
            if selected_exam:
                c1, c2 = st.columns(2)
                with c1:
                    st.write(f"**Ders:** {selected_exam['course']}")
                    st.write(f"**Mevcut:** {selected_exam['date'].strftime('%d.%m.%Y')} - {selected_exam['time_str']}")
                    
                    if st.button("🗑️ Bu Sınavı Sil", type="primary"):
                        st.session_state.exams = [e for e in st.session_state.exams if e['id'] != selected_id]
                        recalculate_invigilator_loads()
                        st.success("Silindi!")
                        st.rerun()
                        
                with c2:
                    st.subheader("Tarih/Saat Değiştir")
                    new_date = st.date_input("Yeni Tarih", value=selected_exam['date'])
                    new_time = st.selectbox("Yeni Saat", VALID_TIME_SLOTS, index=VALID_TIME_SLOTS.index(selected_exam['time_str']))
                    
                    if st.button("💾 Güncelle ve Taşı"):
                        # 1. Kontrol: O saatte başka sınav var mı? (Kendi hariç)
                        if is_time_slot_totally_occupied(new_date, new_time, exclude_exam_id=selected_id):
                            st.error("Hata: Seçilen saatte başka bir sınav var!")
                        else:
                            # 2. Kaynak Kontrolü ve Yeniden Atama
                            busy_rooms = is_room_booked(new_date, new_time, exclude_exam_id=selected_id)
                            rms, cap = auto_assign_rooms_optimized(selected_exam['student_count'], busy_rooms)
                            
                            if not rms:
                                st.error("Hata: O saatte yeterli boş oda yok!")
                            else:
                                # Eski sınavı listeden çıkar (geçici)
                                st.session_state.exams = [e for e in st.session_state.exams if e['id'] != selected_id]
                                
                                # Yeni kaynakları ata
                                dist = distribute_students(selected_exam['student_count'], rms)
                                assign, people = assign_invigilators_smart(rms, new_date, new_time) # Burası o anki duruma göre tekrar hesaplar
                                
                                # Güncellenmiş sınavı oluştur
                                updated_exam = selected_exam.copy()
                                updated_exam['date'] = new_date
                                updated_exam['time_str'] = new_time
                                updated_exam['rooms'] = rms
                                updated_exam['invigilator_map'] = assign
                                updated_exam['student_dist'] = dist
                                
                                # Kapasite uyarısı güncelle
                                if cap < selected_exam['student_count']:
                                    diff = selected_exam['student_count'] - cap
                                    updated_exam['warning'] = f"⚠️ YETERSİZ: -{diff}"
                                else:
                                    updated_exam['warning'] = ""
                                
                                st.session_state.exams.append(updated_exam)
                                recalculate_invigilator_loads()
                                st.success("Sınav başarıyla taşındı!")
                                st.rerun()

    st.markdown("---")
    st.download_button("📥 Excel İndir (Akıllı Plan)", generate_excel_file(), "Sinav_Programi_Yonetim.xlsx")
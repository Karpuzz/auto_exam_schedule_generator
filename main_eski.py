import streamlit as st
import pandas as pd
from datetime import datetime, time, timedelta
import io
import uuid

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

def is_room_booked(date_obj, time_str, excluded_rooms=[], exclude_exam_id=None):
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

# --- PUANLAMA ---
def calculate_slot_penalty(task_type, std_count, c_lvl, d, ts):
    if is_time_slot_totally_occupied(d, ts):
        return float('inf'), [], 0
    
    busy_rooms = is_room_booked(d, ts)
    rms, cap = auto_assign_rooms_optimized(std_count, busy_rooms)
    
    if not rms: return float('inf'), [], 0
    
    penalty = 0
    if cap < std_count: penalty += 50000

    current_ts_idx = TIME_SLOT_INDEX[ts]
    todays_exams = get_exams_on_date(d)
    
    same_class_exams = [e for e in todays_exams if e['class_level'] == c_lvl]
    if same_class_exams:
        penalty += 1000
        for e in same_class_exams:
            existing_ts_idx = TIME_SLOT_INDEX[e['time_str']]
            distance = abs(current_ts_idx - existing_ts_idx)
            if distance == 0: return float('inf'), [], 0
            elif distance == 1: penalty += 5000 
            elif distance == 2: penalty += 2000
            elif distance >= 3: penalty += 500
                
    neighbor_levels = CLASS_NEIGHBORS.get(c_lvl, [])
    check_slots_idx = []
    if current_ts_idx > 0: check_slots_idx.append(current_ts_idx - 1)
    if current_ts_idx < 4: check_slots_idx.append(current_ts_idx + 1)
    
    for neighbor in neighbor_levels:
        for exam in todays_exams:
            if exam['class_level'] == neighbor:
                ex_idx = TIME_SLOT_INDEX[exam['time_str']]
                if ex_idx in check_slots_idx:
                    penalty += 4000 

    return penalty, rms, cap

# --- GÖZETMEN ATAMA ---
def assign_invigilators_smart(room_list, date, time_str, currently_assigned_in_batch=[], exclude_exam_id=None):
    assignments = {} 
    assigned_people_this_session = []
    
    busy_people = set(currently_assigned_in_batch)
    for exam in st.session_state.exams:
        # Eğer bir sınavı güncelliyorsak, o sınavın ESKİ gözetmenlerini meşgul saymamalıyız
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
        if exclude_exam_id and exam['id'] == exclude_exam_id: continue
        if exam['date'] == date and exam['time_str'] == time_str:
             for ppl in exam['invigilator_map'].values():
                 for p in ppl:
                     if "İlave Gözetmen" in p:
                         try:
                             num = int(p.split()[-1])
                             if num > extra_counter: extra_counter = num
                         except: pass
    for p in all_assigned_now:
        if "İlave Gözetmen" in p:
            try:
                num = int(p.split()[-1])
                if num > extra_counter: extra_counter = num
            except: pass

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

# --- ODA SEÇİMİ ---
def auto_assign_rooms_optimized(student_count, busy_rooms):
    available = {k: v for k, v in ROOM_DB.items() if k not in busy_rooms}
    large_rooms = sorted([k for k, v in available.items() if v > 26], key=lambda x: available[x], reverse=True)
    small_rooms = sorted([k for k, v in available.items() if v <= 26], key=lambda x: available[x], reverse=True)
    
    selected_rooms = []
    capacity_filled = 0
    remaining_students = student_count
    
    while remaining_students > 0:
        room_to_add = None
        if remaining_students <= 26 and len(small_rooms) > 0:
            room_to_add = small_rooms.pop(0)
        else:
            if len(large_rooms) > 0: room_to_add = large_rooms.pop(0)
            elif len(small_rooms) > 0: room_to_add = small_rooms.pop(0)
            else: break 
        
        selected_rooms.append(room_to_add)
        capacity_filled += available[room_to_add]
        remaining_students -= available[room_to_add]
        
    return selected_rooms, capacity_filled

# --- MANUEL EKLEME ---
def add_manual_fixed_exam(course_name, instructor, std_count, c_level_str, date_obj, time_str):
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

# --- BULK PLANLAMA ---
def prepare_tasks(df):
    tasks = []
    if 'Grup' not in df.columns: df['Grup'] = [str(uuid.uuid4()) for _ in range(len(df))]
    else:
        df['Grup'] = df['Grup'].fillna('').astype(str)
        df['Grup'] = df['Grup'].apply(lambda x: str(uuid.uuid4()) if x == '' or x.lower() == 'nan' else x)

    df['is_alpha'] = df['Grup'].apply(lambda x: x[0].isalpha() and not x[0].isdigit() and len(x) < 5)
    
    df_num = df[~df['is_alpha']]
    grp = df_num.groupby('Grup').agg({
        'Dersin adı': lambda x: " / ".join(x.unique()),
        'Dersi veren öğretim elemanı': lambda x: ", ".join(x.unique()),
        'Dersin mevcudu': 'sum', 'Kaçıncı sınıf': 'max'
    }).reset_index()
    for _, r in grp.iterrows(): tasks.append({'type': 'merged', 'data': r})
    
    df_alpha = df[df['is_alpha']]
    for gname, gdata in df_alpha.groupby('Grup'):
        tasks.append({'type': 'batch', 'group_id': gname, 'items': [r for _, r in gdata.iterrows()], 'class_level': gdata['Kaçıncı sınıf'].max()})
    return tasks

def bulk_schedule_exams(df_raw, start_date, end_date):
    fixed_exams = [e for e in st.session_state.exams if e.get('is_fixed', False)]
    st.session_state.exams = fixed_exams
    recalculate_invigilator_loads() # Reset loads based on fixed
    
    st.session_state.overflow_exams = []
    tasks = prepare_tasks(df_raw)
    count = 0; unsched = []
    
    dates = []
    curr = start_date
    while curr <= end_date: dates.append(curr); curr += timedelta(days=1)
    if not dates: return 0, []

    for task in tasks:
        t_name = task['data']['Dersin adı'] if task['type'] == 'merged' else f"Grup {task['group_id']}"
        is_already = False
        for fe in fixed_exams:
            if t_name in fe['course']: is_already = True; break
        if is_already: continue

        c_lvl_raw = task['data']['Kaçıncı sınıf'] if task['type'] == 'merged' else task['class_level']
        c_lvl = CLASS_MAPPING.get(int(c_lvl_raw), "I. SINIF")
        
        best_score = float('inf')
        best_slot = None 
        
        for d in dates:
            for ts in VALID_TIME_SLOTS:
                if task['type'] == 'merged':
                    row = task['data']
                    std = int(row['Dersin mevcudu'])
                    score, rms, cap = calculate_slot_penalty('merged', std, c_lvl, d, ts)
                    if score < best_score:
                        best_score = score
                        best_slot = (d, ts, rms, cap)
                else:
                    temp_rooms = []; possible = True; max_std = 0
                    if is_time_slot_totally_occupied(d, ts): score = float('inf')
                    else:
                        for item in task['items']:
                            std = int(item['Dersin mevcudu'])
                            if std > max_std: max_std = std
                            busy = is_room_booked(d, ts, temp_rooms)
                            rms, cap = auto_assign_rooms_optimized(std, busy)
                            if not rms: possible = False; break
                            temp_rooms.extend(rms)
                        
                        if possible:
                            base_score, _, _ = calculate_slot_penalty('batch', max_std, c_lvl, d, ts) 
                            score = base_score
                        else: score = float('inf')

                    if score < best_score:
                        best_score = score
                        best_slot = (d, ts, None, None)
        
        if best_slot and best_score != float('inf'):
            d, ts, pre_rms, pre_cap = best_slot
            if task['type'] == 'merged':
                row = task['data']
                std = int(row['Dersin mevcudu'])
                dist = distribute_students(std, pre_rms)
                assign, people = assign_invigilators_smart(pre_rms, d, ts)
                
                warn = ""
                if pre_cap < std:
                    diff = std - pre_cap
                    warn = f"⚠️ YETERSİZ: -{diff}"
                    st.session_state.overflow_exams.append(f"{row['Dersin adı']} ({d.strftime('%d.%m')} {ts}) - Eksik: {diff}")
                
                for p in people: 
                    if p in st.session_state.invigilators: st.session_state.invigilators[p] += 1
                    
                st.session_state.exams.append({
                    "id": uuid.uuid4(), "class_level": c_lvl,
                    "course": row['Dersin adı'], "instructor": row['Dersi veren öğretim elemanı'],
                    "date": d, "time_str": ts, "student_count": std,
                    "rooms": pre_rms, "invigilator_map": assign, "student_dist": dist,
                    "warning": warn, "is_elective": False, "group_id": None, "is_fixed": False
                })
                count += 1
            else:
                temp_rooms = []; temp_people = []; batch_sols = []
                for item in task['items']:
                    std = int(item['Dersin mevcudu'])
                    busy = is_room_booked(d, ts, temp_rooms)
                    rms, cap = auto_assign_rooms_optimized(std, busy)
                    temp_rooms.extend(rms)
                    assign, people = assign_invigilators_smart(rms, d, ts, temp_people)
                    temp_people.extend(people)
                    
                    warn = ""
                    if cap < std:
                        diff = std - cap
                        warn = f"⚠️ YETERSİZ: -{diff}"
                        st.session_state.overflow_exams.append(f"{item['Dersin adı']} ({d.strftime('%d.%m')} {ts}) - Eksik: {diff}")
                    
                    batch_sols.append({'item': item, 'rooms': rms, 'map': assign, 'ppl': people, 'warn': warn})
                
                for sol in batch_sols:
                    row = sol['item']; std = int(row['Dersin mevcudu']); dist = distribute_students(std, sol['rooms'])
                    for p in sol['ppl']:
                        if p in st.session_state.invigilators: st.session_state.invigilators[p] += 1
                    st.session_state.exams.append({
                        "id": uuid.uuid4(), "class_level": c_lvl,
                        "course": row['Dersin adı'], "instructor": row['Dersi veren öğretim elemanı'],
                        "date": d, "time_str": ts, "student_count": std,
                        "rooms": sol['rooms'], "invigilator_map": sol['map'], "student_dist": dist,
                        "warning": sol['warn'],
                        "is_elective": True, "group_id": task['group_id'], "is_fixed": False
                    })
                count += 1
        else:
            unsched.append(t_name)

    return count, unsched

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
        m_c = st.text_input("Ders Adı"); m_i = st.text_input("Hoca"); m_s = st.number_input("Sayı", 1, value=50)
        m_l = st.selectbox("Sınıf", CLASS_LEVELS)
        c1, c2 = st.columns(2)
        with c1: m_d = st.date_input("Tarih", datetime(2025,11,10))
        with c2: m_t = st.selectbox("Saat", VALID_TIME_SLOTS)
        if st.button("Ekle (Sabitle)"):
            if m_c: 
                ok, msg = add_manual_fixed_exam(m_c, m_i, m_s, m_l, m_d, m_t)
                if ok: st.success(msg); st.rerun()
                else: st.error(msg)

    st.markdown("---")
    st.header("Otomatik Planla")
    up = st.file_uploader("Excel/CSV", type=['xlsx','csv'])
    c1, c2 = st.columns(2)
    with c1: s_date = st.date_input("Başlangıç", datetime(2025,11,10))
    with c2: e_date = st.date_input("Bitiş", datetime(2025,11,16))
    
    if up and st.button("🚀 Planla"):
        try:
            if up.name.endswith('.csv'): df = pd.read_csv(up)
            else: df = pd.read_excel(up)
            progress_bar = st.progress(0)
            cnt, uns = bulk_schedule_exams(df, s_date, e_date)
            progress_bar.progress(100)
            st.success(f"{cnt} sınav yerleşti.")
            if uns: st.error(f"Yerleşemeyenler: {uns}")
        except Exception as e: st.error(str(e))
        
    if st.button("Tümünü Temizle"): 
        st.session_state.exams=[]; st.session_state.invigilators={n:0 for n in FIXED_INVIGILATOR_COLUMNS}; st.rerun()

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
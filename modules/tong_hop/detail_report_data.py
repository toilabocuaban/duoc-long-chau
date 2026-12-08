"""Prepare cell edits for the user's detailed template from one integrated run.

Workbook editing/rendering is handled by the Artifact Tool builder, not this extractor.
"""
import json
from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parents[2]


def assessment_policy(rows, edits=None):
    """Verdicts concern stage outputs/efficiency, never equipment specifications."""
    edits={} if edits is None else edits
    output_labels={
        'Số lượng pallet lẻ loại 2 / ca',
        'Số lượng thùng carton lẻ loại 2, vận chuyển bằng băng tải',
        'Tần suất nhập kho (pallet chẵn + pallet lẻ loại 1)', 'Tần suất xuất kho',
        'Năng suất soạn hàng (hộp thuốc / ngày)', 'Năng suất soạn hàng (hộp thuốc / giờ)',
        'Số hộp thuốc AGV đưa từ khu lưu trữ ra Trạm Picking',
        'Hiệu suất làm việc của OP', 'Thời gian đi bộ của OP (hiện tại 60%)',
    }
    for i,row in enumerate(rows,1):
        label=str(row[1] or '').strip()
        if not label or i<6: continue
        address=f'H{i}'
        text=edits.get(address,row[7])
        if label not in output_labels and isinstance(text,str) and (
                'đạt' in text.casefold() or text=='Khác GP'):
            edits[address]=None
        folded=label.casefold()
        util=edits.get(f'F{i}',row[5])
        if isinstance(util,(int,float)) and (
                folded.startswith('khu vực unpack box') or folded.startswith('lộ tuyến')):
            edits[address]=f'Bận {util:.1%}; '+('mức sử dụng thấp' if util<.35 else 'còn dư địa' if util<.85 else 'sát giới hạn')
    return edits


def changes(result, template):
    w = openpyxl.load_workbook(template, data_only=True)
    s = w.active
    r = result
    mb = r['module_bao_cao']
    v, k, so = mb['van_chuyen'], mb['kho'], mb['sorting']
    mods = r['tham_so']['module']
    vc, kh, sorting = mods['van_chuyen'], mods['kho'], mods['sorting']
    base, specs = r['base_config_snapshot'], r['model_specs']
    carton = base['carton_specs']
    cells = {}
    floor = 1
    section = ''
    spiral = 0
    lift = 0
    vehicle = 0

    def setcell(row, col, value):
        cells[f'{col}{row}'] = value

    def dims(group):
        return '×'.join(str(x) for x in specs[group]['dimensions_mm'])

    def workers(group, f):
        return [x for x in v['cong_nhan'][group] if x['tang'] == f]

    def avg(group, f):
        xs = workers(group, f)
        return sum(x['lam_viec'] for x in xs) / max(1, len(xs)) / 100

    def route(code, f):
        def get(c):
            x = next((x for x in v['lo_tuyen'] if x['ma'] == c), None)
            return x['theo_tang'].get(str(f), 0) if x else 0
        # P1 goods-to-person visits (PK-P1V) replace the rack exchanges (PK-P1R)
        return get(code) + (get('PK-P1V') if code == 'PK-P1R' else 0)

    def stage(key):
        return next(x['dau_ra'] for x in r['cong_doan'] if x.get('chay_rieng_khoa') == list(key))

    simple = {
        'Số ca làm việc mỗi ngày': 1, 'Thời gian làm việc mỗi ca': r['ca_s']/3600,
        'Số ngày mô phỏng liên tục': r['so_ngay'], 'Số lượng SKU': carton['sku_count'],
        'Số lượng cửa nhập': 2, 'Số lượng cửa xuất': 8, 'Số cổng xuất (2 cổng / tầng)': 8,
        'Số lượng shuttle': 10, 'Số ô buffer': 8,
        '   trong đó: lệnh xuất bóc hết pallet': k['tong']['xuat_het'],
        '   trong đó: lệnh xuất tạm (bóc một phần rồi hoàn kho)': k['tong']['xuat_tam'],
        'Kích thước pallet loại thấp (D×R×C)': '×'.join(str(round(x*1000)) for x in base['pallet_size']),
        'Kích thước pallet loại cao (D×R×C)': '×'.join(str(round(x*1000)) for x in base['odd_pallet_size']),
        'Số lượng vị trí buffer đặt pallet lẻ cấp lên băng tải': sorting['spot_count'],
        'Số lượng công nhân bốc thùng lên băng (W2)': sorting['operator_count'],
        'Thời gian thao tác: bốc 1 thùng lên băng': '–'.join(str(x) for x in sorting['loose_unpack_s_range']),
        'Tỉ lệ SKU là thuốc': carton['drug_pct'], 'Tỉ lệ SKU non thuốc': carton['non_drug_pct'],
        'Số lượng pallet lẻ loại 2 / ca': stage(('sorting','pallet_het')),
        'Số lượng thùng carton lẻ loại 2, vận chuyển bằng băng tải': stage(('sorting','thung_den_tang')),
        'Số thùng carton trên 1 pallet lẻ loại 2': r['ke_hoach']['thung_le']/r['ke_hoach']['pallet_sorting'],
        'Kích thước thùng carton lớn nhất (D×R×C)': '400×300×250',
        'Kích thước thùng carton nhỏ nhất (D×R×C)': '400×300×250',
        'Khối lượng thùng carton nhỏ nhất': carton['min_weight_kg'],
        'Khối lượng thùng carton lớn nhất': carton['max_weight_kg'],
        'Kích thước rack chứa tote (D×R×C)': dims('rack'), 'Số tầng của rack': specs['rack']['shelves'],
        'Kích thước tote (D×R×C)': dims('tote'),
        'Kích thước trolley chứa thùng carton trống (D×R×C)': dims('trolley'),
        'Kích thước trolley (D×R×C)': dims('trolley'), 'Sức chứa 1 trolley': base['trolley_capacity'],
        'Tải trọng AGV (tối đa)': specs['latent_agv']['rated_payload_kg'],
        'Số ô tập kết trolley': 8, 'Số ô tập kết trolley mỗi tầng': 8,
        'Hệ chuyển hướng: tốc độ': sorting['diverter_speed_mps'],
        'Hệ chuyển hướng: thời gian nâng': sorting['diverter_raise_s'],
        'Tần suất nhập kho (pallet chẵn + pallet lẻ loại 1)': stage(('kho_tu_dong','nhap_cat')),
        'Tần suất xuất kho': stage(('kho_tu_dong','xuat_ra_cong')),
        'Số lượng vị trí lưu trữ (tối thiểu)': r['ton_kho']['suc_chua'],
        'Số vị trí lưu trữ': r['ton_kho']['suc_chua'], 'Tải trọng mỗi vị trí': specs['storage']['rated_slot_payload_kg'],
        '   vị trí pallet cao 1400 mm': specs['storage']['low_slots'],
        '   vị trí pallet cao 1700 mm': specs['storage']['high_slots'],
        'Số tầng lưu trữ': 9, 'Số vị trí mỗi tầng': 1152,
        'Chiều dài khu lưu trữ': specs['storage']['dimensions_m'][0],
        'Chiều rộng khu lưu trữ': specs['storage']['dimensions_m'][1],
        'Quy tắc xuất kho': r.get('inventory_policy',{}).get('rule','FIFO'),
        'Chiều cao kho tận dụng (chiều cao thông thủy)': max(base['storage_levels']),
        'Tải trọng AGV forklift tối đa': specs['forklift']['rated_payload_kg'],
        'Chiều cao AGV forklift nâng pallet tối đa': specs['forklift']['max_lift_mm'],
        'Tồn kho đầu kỳ': r['ton_kho']['dau'], 'Tồn kho cuối kỳ': r['ton_kho']['cuoi'],
        'Tốc độ xe nâng người lái (tối đa)': kh['agv_speed'],
        'Tốc độ AGV forklift tối đa': r['unpack_forklift']['speed_mps'],
        'Tốc độ băng tải xích của thang (tối đa)': kh['conveyor_speed'],
        'Tốc độ nâng (tối đa)': kh['lift_speed'], 'Số điểm dừng': 9,
        'Tải trọng': specs['lift']['rated_payload_kg'],
        'Tải trọng tối đa': specs['latent_agv']['rated_payload_kg'],
        'Chiều cao nâng': specs['shuttle']['lift_mm'],
        'Gia tốc (tối thiểu)': kh['shuttle_acceleration'],
        'Thời gian chạy liên tục trước khi sạc': kh['shuttle_continuous_hours'],
        'Thời gian sạc': kh['shuttle_charge_hours'],
        'Tốc độ di chuyển (tối đa)': kh['shuttle_speed'],
        'Số hộp thuốc trong 1 thùng (lấy từng hộp vào tote)': vc['units_per_carton'],
        'Thời gian thao tác: mở 1 thùng': vc['u1_open_carton_s'],
        'Thời gian thao tác: lấy 1 hộp vào tote': vc['u1_pick_box_s'],
        'Số tote trên 1 rack': specs['rack']['totes'],
        'Số trạm Picking': 14, 'Số trạm': 6, 'Số trạm unpack': 6,
        'Số hộp thuốc trong 1 thùng thành phẩm': vc['units_per_pack_carton'],
        'Thời gian thao tác: đóng 1 hộp vào thùng': vc['p1_pack_unit_s'],
        'Thời gian thao tác: lấy thùng rỗng + đặt thùng xong sang bên': vc['p1_carton_handle_s'],
        'Năng suất soạn hàng (hộp thuốc / ngày)': v['tong']['p1_dong_goi'] * vc['units_per_pack_carton'],
        'Năng suất soạn hàng (hộp thuốc / giờ)': v['tong']['p1_dong_goi'] * vc['units_per_pack_carton'] / (r['ca_s']/3600),
        'Số hộp thuốc AGV đưa từ khu lưu trữ ra Trạm Picking': sum(v['kho_luu_tru']['ra']['lo']),
        'Số AGV Forklift': 1, 'Tốc độ AGV Forklift (tối đa)': r['unpack_forklift']['speed_mps'],
        'Thiết bị đưa pallet từ cổng kho ra trạm unpack': 'AGV Forklift',
        'Thời gian AGV hoạt động liên tục (tối đa)': base['agv_continuous_hours_max'],
        'Thời gian hoạt động liên tục (tối đa)': base['agv_continuous_hours_max'],
        'Thời gian sạc AGV (tối đa)': base['agv_charge_hours_max'],
        'Thời gian sạc (tối đa)': base['agv_charge_hours_max'],
        'Loại AGV': 'AGV Latent (nâng rack)',
        'Thời gian AGV forklift hoạt động liên tục (tối đa)': r['unpack_forklift']['duty_hours'],
        'Thời gian AGV forklift sạc (tối đa)': r['unpack_forklift']['charge_hours'],
        'Thời gian pallet nằm ở buffer chờ xe nâng (trung bình)': k['chu_ky_phut']['nhap_cho_xe_nang']['tb'],
        'Số vị trí tối đa có pallet tại cùng 1 thời điểm': k['buffer']['max'],
        'Thời gian từ buffer tới khi pallet cất xong lên kệ (trung bình)': k['chu_ky_phut']['nhap_buffer_den_cat']['tb'],
        'Thời gian từ lúc có lệnh xuất tới khi pallet ra cổng tầng (trung bình)': k['chu_ky_phut']['xuat_lenh_den_cong']['tb'],
        'Thời gian pallet nằm ở cổng chờ được kéo đi (trung bình)': v['chu_ky_phut']['cong_cho_keo']['tb']*60,
    }
    unavailable = {'Số order line mỗi ngày', 'Thời gian đi bộ của OP (hiện tại 60%)', 'Sai lệch đơn hàng',
                   'Khối lượng pallet (nhẹ nhất)', 'Khối lượng pallet (nặng nhất)',
                   'Kích thước hộp thuốc lớn nhất (D×R×C)', 'Kích thước hộp thuốc nhỏ nhất (D×R×C)',
                   'Khối lượng hộp thuốc nhỏ nhất', 'Khối lượng hộp thuốc lớn nhất', 'Thời gian lưu kho'}
    # Preserve the template and fill existing rows; no results from different runs are retained.
    for i in range(7, s.max_row+1):
        label = s.cell(i,2).value
        if not isinstance(label,str):
            continue
        label = label.rstrip()
        setcell(i,'H',None)
        if label == 'Phạm vi':
            setcell(i,'H',s.cell(i,8).value)
            continue
        if isinstance(s.cell(i,5).value,(int,float)):
            setcell(i,'E','—')
        if label.startswith('Băng tải xoắn'):
            spiral += 1; section='spiral'
        elif label.startswith(('Hệ băng tải sorting','Băng tải sorting')): section='sorting'
        elif label.startswith('Khu vực unpack box'): section='u1'; floor=int(label.split('box ')[1].split()[0])
        elif label.startswith('Lộ tuyến vận chuyển Rack về khu lưu trữ carton'): section='u1_agv'; floor=int(label[-1])
        elif label.startswith('Khu vực unpack Pallet sau xuất kho'): section='forklift'; floor=int(label[-1])
        elif label.startswith('Trạm unpack box sau xuất kho'): section='u2'; floor=int(label[-1])
        elif label.startswith('Lộ tuyến vận chuyển rack về khu lưu trữ — tầng'): section='u2_agv'; floor=int(label[-1])
        elif label.startswith('Lộ tuyến cấp rack / trolley ra Trạm Picking'): section='p1_agv'; floor=int(label[-1])
        elif label.startswith('Trạm Picking (P1) — tầng'): section='p1'; floor=int(label[-1])
        elif label.startswith('4-Way Shuttle'): section='shuttle'
        elif label.startswith('Thang nâng nhập'): section='in_lift'; lift=int(label.split()[3])
        elif label.startswith('Thang nâng xuất'): section='out_lift'; lift=int(label.split()[3])
        elif label.startswith('Xe nâng '): section='warehouse_forklift'; vehicle=int(label.split()[2])
        if label in simple: setcell(i,'E',simple[label])
        if label in unavailable: setcell(i,'E','—')
        if label == 'Chiều cao băng tải (so với mặt đất)':
            setcell(i,'D',[5.1,9.6,14.3][spiral-1])
            setcell(i,'E',base['output_levels'][spiral]+.6)
        if label in ('Tốc độ băng tải','Tốc độ băng tải belt thẳng (tối đa)'): setcell(i,'E',sorting['carton_conveyor_speed'])
        if label in ('Hệ chuyển hướng: thời gian nâng',): setcell(i,'D',.3)
        if label in ('Số lượng công nhân','Số công nhân'):
            setcell(i,'E',14 if section=='p1' else 12 if section=='u2' else 6)
        fdata=next(x for x in v['theo_tang'] if x['tang']==floor)
        if label=='Số pallet vận chuyển':
            value=fdata['z05_keo'] if section=='forklift' else k['xe_nang'][vehicle-1].get('pallet',k['xe_nang'][vehicle-1].get('chuyen'))
            setcell(i,'E',value)
        if label=='Quãng đường di chuyển' and section=='warehouse_forklift':
            setcell(i,'E',k['xe_nang'][vehicle-1].get('quang_duong_m'))
        if label=='Số thùng carton unpack': setcell(i,'E',fdata['u2_boc'])
        if label.startswith('Tầng ') and ': số pallet được kéo khỏi cổng' in label:
            f=int(label.split()[1].rstrip(':'))
            setcell(i,'E',next(x['z05_keo'] for x in v['theo_tang'] if x['tang']==f))
        if section in ('in_lift','out_lift'):
            lid=('in_lift_' if section=='in_lift' else 'out_lift_')+str(lift-1)
            ldata=next(x for x in k['thang'] if x['id']==lid)
            for text,key in [('Số pallet đưa lên kệ','nhap'),('Số pallet đưa ra cổng tầng','xuat'),('Số pallet hoàn đưa về kệ','hoan')]:
                if label==text: setcell(i,'E',ldata[key])
            if label=='Thời gian pallet chờ thang (trung bình)':
                setcell(i,'E',k['chu_ky_phut']['nhap_cho_thang' if section=='in_lift' else 'xuat_cho_thang']['tb']*60)
        if label=='Số thùng thành phẩm đóng gói': setcell(i,'E',fdata['p1_dong_goi'])
        if label=='Số hộp thuốc đã soạn': setcell(i,'E',fdata['p1_dong_goi']*vc['units_per_pack_carton'])
        if label=='Hiệu suất làm việc của OP': setcell(i,'E',avg('P1',floor)*100)
        if label=='Số AGV': setcell(i,'E',5 if section=='p1_agv' else 2)
        if label in ('Tốc độ (tối đa)','Tốc độ AGV (tối đa)'): setcell(i,'E',vc['p1_agv_speed'] if section=='p1_agv' else vc['u1_agv_speed'])
        if label=='Số chuyến AGV đưa rack hộp thuốc về khu lưu trữ carton': setcell(i,'E',route('UNP-U1R',floor))
        if label=='Số chuyến AGV đưa trolley thùng carton trống về Khu vực tập kết carton trống': setcell(i,'E',route('UNP-U1T',floor))
        for text,code in [('Số chuyến đưa rack hộp thuốc về khu lưu trữ','UNP-U2R'),
                          ('Số chuyến đưa trolley thùng carton trống về Khu vực tập kết (06)','UNP-U2T'),
                          ('Số chuyến đưa rack hộp thuốc ra Trạm Picking','PK-P1R'),
                          ('Số chuyến đưa trolley thùng carton trống ra Trạm Picking','PK-P1T')]:
            if label==text: setcell(i,'E',route(code,floor))
        if section=='shuttle' and label=='Tải trọng tối đa': setcell(i,'E',1000)
        if label=='Số AGV Forklift': setcell(i,'G','xe / tầng')
        if label=='Tốc độ AGV Forklift (tối đa)': setcell(i,'G','m/s')
        # Refresh utilisation in section headers, never keep historical values.
        if s.cell(i,6).value is not None:
            utilisation=None
            if section in ('u1','u2','p1'): utilisation=avg({'u1':'U1','u2':'U2','p1':'P1'}[section],floor)
            if section.endswith('_agv'):
                group={'u1_agv':'U1','u2_agv':'U2','p1_agv':'P1'}[section]
                # Hiệu suất AGV = chạy + chờ (traffic / trong nhiệm vụ) + chờ pick tại trạm
                xs=[x.get('hieu_suat',x['lam_viec']+x.get('cho',0.)) for x in v['agv'] if x['tang']==floor and x['nhom']==group]
                utilisation=sum(xs)/max(1,len(xs))/100
            if section=='forklift':
                utilisation=sum(max(0,min(r['ky_danh_gia_s'],x['end_s'])-x['start_s']) for x in r['unpack_forklift']['records']
                                if x['floor']==floor and x['kind']=='task')/r['ky_danh_gia_s']
            if section=='warehouse_forklift': utilisation=k['xe_nang'][vehicle-1]['lam_viec']/100
            if section in ('in_lift','out_lift'): utilisation=ldata['lam_viec']/100
            if label=='Buffer nhập kho': utilisation=k['buffer']['tb']/8
            if label=='Hệ rack lưu trữ': utilisation=r['ton_kho']['cuoi']/r['ton_kho']['suc_chua']
            if label.startswith('4-Way Shuttle'): utilisation=k['tb_shuttle_chinh']['lam_viec']/100
            if label=='Số lượng công nhân bốc thùng lên băng (W2)': utilisation=so['cong_nhan'][0]['lam_viec']/100
            setcell(i,'F',utilisation)
    cells['A2']=f'Mô phỏng tổng 1 ca × 8 giờ; 14 trạm Picking/tầng; 1 AGV Forklift + 1 trụ sạc/tầng. Kết quả: {r["thoi_diem_xuat"]}.'
    # Replace historical conclusions with conclusions of this run only.
    for i in range(1,s.max_row+1):
        text=s.cell(i,1).value
        if isinstance(text,str) and i>300 and not text.startswith('II.'):
            cells[f'A{i}']=None
    conclusion=next(i for i in range(1,s.max_row+1) if str(s.cell(i,1).value).startswith('II.'))
    cells[f'A{conclusion+1}']=f'Nhập kho: {stage(("kho_tu_dong","nhap_cat"))}/280 pallet. Xuất kho: {stage(("kho_tu_dong","xuat_ra_cong"))}/400 pallet.'
    cells[f'A{conclusion+2}']=f'Picking: {v["tong"]["p1_dong_goi"]*vc["units_per_pack_carton"]:,}/800.000 hộp. Đánh giá trên 56 trạm.'
    extras=[
        ['Tải trọng định mức rack',None,500,specs['rack']['rated_payload_kg'],None,'kg'],
        ['Kích thước AGV Latent (D×R×C)',None,'950×650×250',dims('latent_agv'),None,'mm'],
        ['Tải trọng định mức băng tải',None,50,specs['belt']['rated_load_kg_per_m'],None,'kg/m'],
        ['Hệ chuyển hướng: tải trọng',None,50,specs['diverter']['rated_payload_kg'],None,'kg'],
        ['Hệ chuyển hướng: thời gian hạ',None,None,sorting['diverter_lower_s'],None,'giây'],
        ['AGV Forklift khu unpack mỗi tầng',None,None,1,None,'xe/tầng'],
        ['Trụ sạc AGV Forklift khu unpack mỗi tầng',None,None,1,None,'trụ/tầng'],
        ['Tổng AGV Forklift khu unpack',None,None,4,None,'xe'],
        ['Tổng trụ sạc AGV Forklift khu unpack',None,None,4,None,'trụ'],
    ]
    # Remove explanatory cell comments/notes in the table; keep only short verdicts.
    for i in range(7,s.max_row+1):
        label=s.cell(i,2).value
        if label and label!='Phạm vi':
            gp=cells.get(f'D{i}',s.cell(i,4).value)
            value=cells.get(f'E{i}',s.cell(i,5).value)
            khv=s.cell(i,3).value
            if isinstance(value,(int,float)) and isinstance(khv,(int,float)) and khv and 'suất' in str(label):
                cells[f'H{i}']='Đạt' if value>=khv else 'Chưa đạt'
            elif gp is not None and value not in (None,'—'):
                maximum = isinstance(gp,(int,float)) and isinstance(value,(int,float)) and any(x in str(label) for x in ('tối đa','Tốc độ','Tải trọng'))
                cells[f'H{i}']='Đạt' if (value<=gp if maximum else gp==value) else 'Khác GP'
    # Apply the user's review comments by label/context rather than historical row numbers.
    spiral_index=sorting_index=0
    first_agv_limit=True
    walking=r.get('p1_walking',{}).get('records',[])
    walk_seconds=sum(x['walking_s'] for x in walking)
    walk_pct=100*walk_seconds/(56*r['ky_danh_gia_s'])
    for i in range(6,s.max_row+1):
        label=str(s.cell(i,2).value or '').strip()
        comment=s.cell(i,9).value if s.max_column>=9 else None
        if comment and i>5: cells[f'J{i}']='Đã xử lý'
        if label=='Tốc độ AGV (tối đa)':
            if first_agv_limit:
                cells[f'E{i}']=2
                cells[f'H{i}']='Giới hạn thiết bị; U1 vận hành 0,9 m/s'
                first_agv_limit=False
            else:
                cells[f'B{i}']='Vận tốc AGV vận hành'
        if label=='Tốc độ AGV Forklift (tối đa)':
            cells[f'B{i}']='Vận tốc AGV Forklift vận hành'
            cells[f'J{i}']='1 m/s theo file đã sửa'
        if label=='Tốc độ AGV forklift tối đa':
            cells[f'E{i}']=1.5
            cells[f'H{i}']='Giới hạn thiết bị; unpack vận hành 1 m/s'
        if label.startswith('Băng tải xoắn'):
            spiral_index+=1
            x=r.get('conveyor_usage',{}).get(f'spiral_{spiral_index}')
            if x:
                cells[f'F{i}']=x['occupancy_pct']/100
                cells[f'H{i}']='Có hàng trên băng '+f'{x["occupancy_pct"]:.1f}% thời gian ca'
        if label.startswith(('Hệ băng tải sorting','Băng tải sorting')):
            sorting_index+=1
            x=r.get('conveyor_usage',{}).get(f'sorting_{sorting_index}')
            if x:
                cells[f'F{i}']=x['occupancy_pct']/100
                cells[f'H{i}']='Có hàng trên băng '+f'{x["occupancy_pct"]:.1f}% thời gian ca'
        if label=='Buffer nhập kho':
            cells[f'F{i}']=k['buffer']['max']/8
            cells[f'H{i}']=f'Chiếm dụng cao nhất {k["buffer"]["max"]}/8 ô; chưa đầy'
        if label=='Hệ rack lưu trữ':
            cells[f'H{i}']=f'Còn {r["ton_kho"]["suc_chua"]-r["ton_kho"]["cuoi"]:,} vị trí trống'
        if label=='Tồn kho đầu kỳ':
            delta=r['ton_kho']['cuoi']-r['ton_kho']['dau']
            cells[f'H{i}']=f'Sau ca tăng {delta:+,} vị trí có pallet'
        if label.startswith(('Thang nâng','4-Way Shuttle','Khu vực unpack Pallet sau xuất kho',
                             'Trạm unpack box sau xuất kho','Lộ tuyến vận chuyển rack','Lộ tuyến cấp rack',
                             'Trạm Picking (P1)')):
            util=cells.get(f'F{i}')
            if isinstance(util,(int,float)):
                cells[f'H{i}']=f'Bận {util:.1%}; '+('mức sử dụng thấp' if util<.35 else 'còn dư địa' if util<.85 else 'sát giới hạn')
        if label=='Hiệu suất làm việc của OP':
            value=cells.get(f'E{i}',s.cell(i,5).value)
            if isinstance(value,(int,float)):
                cells[f'H{i}']='Đạt' if value>=90 else f'Không đạt ({value:.1f}% < 90%)'
        if label in ('Kích thước pallet loại thấp (D×R×C)','Kích thước pallet loại cao (D×R×C)'):
            sizes=base['pallet_size'] if 'thấp' in label else base['odd_pallet_size']
            cells[f'E{i}']='×'.join(str(round(x*1000)) for x in (min(sizes[:2]),max(sizes[:2]),sizes[2]))
            cells[f'H{i}']='Đạt'
            cells[f'J{i}']='Thống nhất D×R; giữ hướng đặt pallet trong kho'
        if label=='Thời gian đi bộ của OP (hiện tại 60%)':
            cells[f'E{i}']=walk_pct
            cells[f'H{i}']='Đạt' if walk_pct<=10 else 'Không đạt'
            cells[f'J{i}']='Tách từ thời gian xử lý thùng; không cộng trùng'
        if label in ('Kích thước hộp thuốc lớn nhất (D×R×C)','Kích thước hộp thuốc nhỏ nhất (D×R×C)'):
            cells[f'E{i}']='70×147×200'
            cells[f'H{i}']='Hộp đơn trong cụm 2×2 của mô hình'
            cells[f'J{i}']='Cụm 2×2: 146×303×200 mm'
        if label=='Số order line mỗi ngày':
            cells[f'E{i}']='—';cells[f'H{i}']='Chờ làm rõ';cells[f'J{i}']='Giữ theo yêu cầu'
        if label=='Quy tắc xuất kho':
            cells[f'E{i}']=r['inventory_policy']['rule'];cells[f'H{i}']='Đạt thứ tự FEFO'
            cells[f'J{i}']='Lô/hạn dùng giả lập; giữ nguyên khi hoàn pallet'
        if label=='Thời gian lưu kho':
            cells[f'D{i}']=5;cells[f'E{i}']='—'
            cells[f'H{i}']='Mục tiêu 5 ngày; một ca chưa đủ đánh giá'
            cells[f'J{i}']='Đã bỏ 8,64 ngày; không thay kết quả bằng mục tiêu'
        if label.startswith(('Khối lượng','Tỉ lệ SKU')) or label=='Số lượng SKU':
            if s.cell(i,8).value=='Không mô phỏng' or s.cell(i,5).value is None:
                cells[f'E{i}']=None;cells[f'H{i}']='Không mô phỏng'
        if label=='Số lượng thùng carton lẻ loại 2, vận chuyển bằng băng tải':
            cells[f'H{i}']='Đạt' if cells[f'E{i}']>=3600 else 'Không đạt'
        if label=='Số thùng carton trên 1 pallet lẻ loại 2':
            cells[f'H{i}']='Đạt' if cells[f'E{i}']==30 else 'Không đạt'
    extras.extend([
        ['Nguồn dữ liệu lô / hạn dùng FEFO',None,None,'Giả lập; tuổi tồn đầu kỳ 0–5 ngày',None,None],
        ['Định nghĩa mức sử dụng băng tải',None,None,'Thời gian có ít nhất 1 thùng / thời gian ca',None,None],
        ['Vận tốc đi bộ OP Picking',None,None,r.get('p1_walking',{}).get('speed_mps'),None,'m/s'],
        ['Thời gian OP Picking đi bộ',None,None,walk_seconds/3600,None,'giờ-người/ca'],
        ['Quãng đường OP Picking đi bộ',None,None,sum(x['distance_m'] for x in walking),None,'m/ca'],
        ['Lưu kho trung bình của pallet chọn xuất',None,None,r['inventory_policy']['residence_days_mean'],None,'ngày'],
    ])
    cells['J4']='Phản hồi / xử lý'
    assessment_policy(list(s.values),cells)
    return {'cells':cells,'last_row':s.max_row,'extra_rows':extras,'result_time':r['thoi_diem_xuat']}


if __name__=='__main__':
    import sys
    result=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    template=ROOT/'.codex-work/gp-report/template_user_comments.xlsx'
    target=ROOT/'.codex-work/gp-report/changes.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(changes(result,template),ensure_ascii=False,indent=2),encoding='utf-8')
    print(target)

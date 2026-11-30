param([switch]$SelfTest)
# Bảng cấu hình thông số đầu vào của từng module (modules/<module>/<..>_config.json).
# Chỉ thay giá trị trên đúng dòng của khoá, giữ nguyên ghi chú và định dạng file.
$ErrorActionPreference='Stop'
$utf8=New-Object Text.UTF8Encoding($false)
$modules=@(
    @{Name='1. Docking';     File='modules\docking\docking_config.json';       Run='21-Docking-Bao-Cao.cmd'},
    @{Name='2. Kho tự động'; File='modules\kho_tu_dong\kho_config.json';       Run='23-Kho-Bao-Cao.cmd'},
    @{Name='3. Sorting';     File='modules\sorting\sorting_config.json';       Run='24-Sorting-Bao-Cao.cmd'},
    @{Name='4. Vận chuyển';  File='modules\van_chuyen\van_chuyen_config.json'; Run='25-Van-Chuyen-Bao-Cao.cmd'},
    @{Name='Tổng hợp';       File='modules\tong_hop\tong_hop_config.json';     Run='29-Tong-Hop-Bao-Cao.cmd'}
)

function Read-ModuleConfig($path){
    $text=[IO.File]::ReadAllText($path,$utf8)
    $notes=(ConvertFrom-Json $text)._ghi_chu
    # Value lines are the ones after the _ghi_chu block (which repeats the same key names).
    $lines=$text -split "`n"
    $items=@(); $inNotes=$false
    for($i=0;$i -lt $lines.Count;$i++){
        $line=$lines[$i].TrimEnd("`r")
        if($line -match '^\s*"_ghi_chu"\s*:\s*\{'){ $inNotes=$true; continue }
        if($inNotes){ if($line -match '^\s*\}\s*,?\s*$'){ $inNotes=$false }; continue }
        if($line -match '^(\s*"([^"_][^"]*)"\s*:\s*)(.*?)(\s*,?\s*)$'){
            $items+=[pscustomobject]@{Index=$i;Prefix=$Matches[1];Key=$Matches[2];Raw=$Matches[3];Suffix=$Matches[4];Note=[string]$notes.($Matches[2])}
        }
    }
    return @{Lines=$lines;Items=$items}
}

function Get-Kind($raw){
    if($raw -eq 'null'){return 'null'}
    if($raw -eq 'true' -or $raw -eq 'false'){return 'bool'}
    if($raw.StartsWith('"')){return 'string'}
    if($raw.StartsWith('[')){return 'list'}
    return 'number'
}

# Text shown in the form -> JSON literal; throws when the type does not match the current value.
function ConvertTo-Literal($old,$new){
    $new=$new.Trim()
    $kind=Get-Kind $old
    if($kind -eq 'string'){ return '"'+($new.Trim('"') -replace '\\','\\' -replace '"','\"')+'"' }
    if($new -eq ''){ $new='null' }
    $number='-?\d+(\.\d+)?'
    $newKind=if($new -eq 'null'){'null'}elseif($new -match '^(true|false)$'){'bool'}elseif($new -match "^$number$"){'number'}
             elseif($new -match "^\[\s*$number(\s*,\s*$number)*\s*\]$"){'list'}else{'invalid'}
    $ok=switch($kind){
        'null'  { $newKind -in 'null','number' }
        'number'{ $newKind -in 'number','null' }
        default { $newKind -eq $kind }
    }
    if(-not $ok){ throw "Giá trị '$new' không hợp lệ (giá trị hiện tại: $old). Số thập phân dùng dấu chấm; danh sách dạng [a, b]." }
    if($kind -eq 'list' -and $old -match '^\[[^,]*,[^,]*\]$' -and ($new -split ',').Count -ne 2){ throw "Cần đúng 2 giá trị dạng [min, max], nhận '$new'." }
    return $new
}

function Get-Display($raw){ if((Get-Kind $raw) -eq 'string'){ return $raw.Trim('"') }; return $raw }

# $values: key -> text from the form. Returns $true when the file changed.
function Save-ModuleConfig($path,$values){
    $cfg=Read-ModuleConfig $path
    $lines=$cfg.Lines; $changed=$false
    foreach($it in $cfg.Items){
        if(-not $values.ContainsKey($it.Key) -or $values[$it.Key] -ceq (Get-Display $it.Raw)){ continue }
        try { $literal=ConvertTo-Literal $it.Raw $values[$it.Key] } catch { throw "$($it.Key): $($_.Exception.Message)" }
        $cr=if($lines[$it.Index].EndsWith("`r")){"`r"}else{''}
        $lines[$it.Index]=$it.Prefix+$literal+$it.Suffix+$cr
        $changed=$true
    }
    if($changed){
        $text=$lines -join "`n"
        $null=ConvertFrom-Json $text   # never write a broken file
        [IO.File]::WriteAllText($path,$text,$utf8)
    }
    return $changed
}

if($SelfTest){
    foreach($m in $modules){
        $src=Join-Path $PSScriptRoot $m.File
        $tmp=[IO.Path]::GetTempFileName(); Copy-Item $src $tmp -Force
        $cfg=Read-ModuleConfig $tmp
        $expected=@((ConvertFrom-Json ([IO.File]::ReadAllText($src,$utf8))).PSObject.Properties.Name | Where-Object { $_ -ne '_ghi_chu' })
        if($cfg.Items.Count -ne $expected.Count){ throw "$($m.File): đọc được $($cfg.Items.Count)/$($expected.Count) khoá" }
        $same=@{}; foreach($it in $cfg.Items){ $same[$it.Key]=Get-Display $it.Raw }
        if(Save-ModuleConfig $tmp $same){ throw "$($m.File): lưu không đổi gì nhưng file bị sửa" }
        if(-not (Save-ModuleConfig $tmp @{days='3'})){ throw "$($m.File): không lưu được days" }
        if((ConvertFrom-Json ([IO.File]::ReadAllText($tmp,$utf8))).days -ne 3){ throw "$($m.File): days sai sau khi lưu" }
        $diff=@(Compare-Object (Get-Content $src -Encoding UTF8) (Get-Content $tmp -Encoding UTF8))
        if($diff.Count -gt 2){ throw "$($m.File): đổi nhiều hơn 1 dòng" }
        try { Save-ModuleConfig $tmp @{days='abc'} | Out-Null; $bad=$true } catch { $bad=$false }
        if($bad){ throw "$($m.File): nhận giá trị sai" }
        Remove-Item $tmp
        "OK $($m.File): $($cfg.Items.Count) thông số"
    }
    return
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$form=New-Object Windows.Forms.Form
$form.Text='Cấu hình thông số đầu vào theo module'
$form.Size=New-Object Drawing.Size(1180,760); $form.StartPosition='CenterScreen'; $form.Font=New-Object Drawing.Font('Segoe UI',10)

$tabs=New-Object Windows.Forms.TabControl; $tabs.Dock='Fill'; $form.Controls.Add($tabs)
$bar=New-Object Windows.Forms.FlowLayoutPanel; $bar.Dock='Bottom'; $bar.Height=52; $bar.FlowDirection='RightToLeft'; $bar.Padding=New-Object Windows.Forms.Padding(8)
$form.Controls.Add($bar)

foreach($m in $modules){
    $path=Join-Path $PSScriptRoot $m.File
    $page=New-Object Windows.Forms.TabPage; $page.Text=$m.Name
    $grid=New-Object Windows.Forms.DataGridView; $grid.Dock='Fill'
    $grid.AllowUserToAddRows=$false; $grid.AllowUserToDeleteRows=$false; $grid.RowHeadersVisible=$false
    $grid.BackgroundColor=[Drawing.Color]::White; $grid.AutoSizeRowsMode='AllCells'; $grid.EditMode='EditOnEnter'
    $grid.EnableHeadersVisualStyles=$false
    $grid.ColumnHeadersDefaultCellStyle.BackColor=[Drawing.Color]::Black
    $grid.ColumnHeadersDefaultCellStyle.ForeColor=[Drawing.Color]::White
    $null=$grid.Columns.Add('key','Thông số'); $null=$grid.Columns.Add('value','Giá trị'); $null=$grid.Columns.Add('note','Giải thích')
    $grid.Columns['key'].Width=280; $grid.Columns['key'].ReadOnly=$true
    $grid.Columns['value'].Width=180; $grid.Columns['value'].DefaultCellStyle.BackColor=[Drawing.Color]::FromArgb(255,242,204)
    $grid.Columns['note'].AutoSizeMode='Fill'; $grid.Columns['note'].ReadOnly=$true
    $grid.Columns['note'].DefaultCellStyle.WrapMode='True'
    foreach($c in $grid.Columns){ $c.SortMode='NotSortable' }
    foreach($it in (Read-ModuleConfig $path).Items){ $null=$grid.Rows.Add($it.Key,(Get-Display $it.Raw),$it.Note) }
    $page.Controls.Add($grid); $page.Tag=@{Grid=$grid;Path=$path;Run=$m.Run;Name=$m.Name}
    $tabs.TabPages.Add($page)
}
$tabs.BringToFront()

function Save-All {
    try {
        $count=0
        foreach($page in $tabs.TabPages){
            $t=$page.Tag; $null=$t.Grid.EndEdit(); $values=@{}
            foreach($row in $t.Grid.Rows){ $values[[string]$row.Cells['key'].Value]=[string]$row.Cells['value'].Value }
            try { if(Save-ModuleConfig $t.Path $values){ $count++ } } catch { throw "Module $($t.Name) - $($_.Exception.Message)" }
        }
        return $count
    } catch {
        [void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'Chưa lưu được','OK','Warning')
        return -1
    }
}

function Add-Button($text,$action){
    $b=New-Object Windows.Forms.Button; $b.Text=$text; $b.AutoSize=$true; $b.Height=34; $b.Add_Click($action); $bar.Controls.Add($b)
}
Add-Button 'Lưu và chạy báo cáo module đang mở' {
    if((Save-All) -lt 0){ return }
    Start-Process (Join-Path $PSScriptRoot $tabs.SelectedTab.Tag.Run)
}
Add-Button 'Lưu cấu hình' {
    $n=Save-All
    if($n -ge 0){ [void][Windows.Forms.MessageBox]::Show("Đã lưu ($n file thay đổi). Chạy lại báo cáo để áp dụng.",'Hoàn tất') }
}
[void]$form.ShowDialog()

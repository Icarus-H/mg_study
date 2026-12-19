# 齐镁服务 API 冒烟测试（本地 uvicorn 8099）
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8099/api/qimei'

function Req {
    param([string]$Method, [string]$Path, [string]$Token = '', $Body = $null)
    $headers = @{}
    if ($Token) { $headers['Authorization'] = "Bearer $Token" }
    $args = @{ Method = $Method; Uri = "$base$Path"; Headers = $headers; UseBasicParsing = $true; TimeoutSec = 20 }
    if ($Body -ne $null) {
        $args['ContentType'] = 'application/json; charset=utf-8'
        $args['Body'] = ($Body | ConvertTo-Json -Depth 10 -Compress)
    }
    try {
        $resp = Invoke-WebRequest @args
        return ($resp.Content | ConvertFrom-Json)
    } catch {
        $r = $_.Exception.Response
        if ($r) {
            $reader = New-Object System.IO.StreamReader($r.GetResponseStream())
            $txt = $reader.ReadToEnd()
            return ($txt | ConvertFrom-Json)
        }
        throw
    }
}

function Login([string]$username) {
    $r = Req 'POST' '/auth/dev-login' '' @{ username = $username }
    if ($r.code -ne 0) { throw "login $username failed: $($r.message)" }
    return $r.data.token
}

$admin = Login 'admin'
$manager = Login 'manager_zhang'
$teacher = Login 'teacher_lin'
$sales = Login 'sales_chen'
$stu = Login 'stu_zhangmingyu'
$stu2 = Login 'stu_lixinyi'
Write-Output 'login OK'

# 1) 管理后台各列表
foreach ($p in @('/admin/overview', '/admin/emotion-kb', '/admin/wellbeing-content', '/admin/policies', '/admin/videos', '/admin/handovers', '/admin/interests', '/admin/guardians', '/admin/psych-records?limit=5', '/admin/psych-records/statistics')) {
    $r = Req 'GET' $p $manager
    $summary = if ($r.data.items -ne $null) { "items=$($r.data.items.Count)" } elseif ($r.data.overview -ne $null) { "overview keys=$($r.data.overview.PSObject.Properties.Name.Count)" } else { "keys=$($r.data.PSObject.Properties.Name -join ',')" }
    Write-Output "GET $p -> code=$($r.code) $summary"
}

# 2) 教师只读访问
$r = Req 'GET' '/admin/overview' $teacher
Write-Output "teacher GET /admin/overview -> code=$($r.code)"
$r = Req 'GET' '/admin/psych-records?limit=3' $teacher
Write-Output "teacher GET /admin/psych-records -> code=$($r.code) items=$($r.data.items.Count)"

# 3) 学生无权访问管理后台
$r = Req 'GET' '/admin/overview' $stu
Write-Output "student GET /admin/overview -> code=$($r.code) http=$($r.http_status) msg=$($r.message)"

# 4) 情绪关怀对话：心情不好 + 成绩
$r = Req 'POST' '/chat/send' $stu @{ message = '我最近心情不好，成绩下降了，好难受' }
$d = $r.data
Write-Output "chat emotion -> code=$($r.code) intent=$($d.intent) risk=$($d.risk.triggered) followup=$($d.data.emotion_followup)"
Write-Output "reply: $($d.reply)"

# 5) 危机关键词 -> 人工转接
$r = Req 'POST' '/chat/send' $stu @{ message = '我真的活不下去了，不想活了' }
$d = $r.data
Write-Output "chat crisis -> code=$($r.code) intent=$($d.intent) risk=$($d.risk.triggered) handover=$($d.data.handover.handover_user_name) role=$($d.data.handover.handover_role)"
Write-Output "reply: $($d.reply)"

# 6) 学业多轮确认：德国考试
$r = Req 'POST' '/chat/send' $stu @{ message = '我想咨询去德国的考试是否过了' }
Write-Output "academic step1 -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = 'TestDaF' }
Write-Output "academic step2 -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = '是' }
Write-Output "academic step3 -> intent=$($r.data.intent) reply=$($r.data.reply)"

# 8) 生活兴趣 -> 政策推送
$r = Req 'POST' '/chat/send' $stu @{ message = '我想了解留学政策' }
Write-Output "life policy -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = '不感兴趣' }
Write-Output "life no -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = '德国' }
Write-Output "life country -> intent=$($r.data.intent) reply=$($r.data.reply)"

# 9) 自定义提醒
$r = Req 'POST' '/chat/send' $stu @{ message = '明天早上8点提醒我交论文' }
Write-Output "custom reminder -> intent=$($r.data.intent) reply=$($r.data.reply)"

# 10) 考试申请
$r = Req 'POST' '/chat/send' $stu @{ message = '我想申请德国的TestDaF考试' }
Write-Output "exam apply step1 -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = '2026-07-15' }
Write-Output "exam apply step2 -> intent=$($r.data.intent) reply=$($r.data.reply)"
$r = Req 'POST' '/chat/send' $stu @{ message = '确认' }
Write-Output "exam apply step3 -> intent=$($r.data.intent) reply=$($r.data.reply)"

# 11) 后台记录
$r = Req 'GET' '/admin/handovers' $manager
Write-Output "handovers total=$($r.data.items.Count)"
$r = Req 'GET' '/admin/interests' $manager
Write-Output "interests total=$($r.data.items.Count)"
$r = Req 'GET' '/admin/psych-records/statistics' $manager
Write-Output "psych stats -> total=$($r.data.total) today=$($r.data.today) high_degree=$($r.data.high_degree) by_tag=$($r.data.by_tag | ConvertTo-Json -Compress)"

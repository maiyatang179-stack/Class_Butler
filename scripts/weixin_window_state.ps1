# Inspect accessible controls without collecting contact names or chat content.
Add-Type -AssemblyName UIAutomationClient
$state = 'closed'
foreach ($process in Get-Process Weixin -ErrorAction SilentlyContinue) {
    if (-not $process.MainWindowHandle) { continue }
    try {
        $root = [System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
        $class = $root.Current.ClassName
        if ($class -eq 'mmui::MainWindow') {
            [Console]::WriteLine('main')
            exit 0
        }
        if ($class -eq 'mmui::LoginWindow') { $state = 'login' }
        elseif ($class -eq 'Qt51514QWindowIcon' -and $state -ne 'login') {
            $state = 'desktop'
            $controls = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($control in $controls) {
                if ($control.Current.ClassName -eq 'mmui::MainWindow') {
                    [Console]::WriteLine('main')
                    exit 0
                }
            }
        }
        elseif ($state -eq 'closed') { $state = 'unknown' }
    } catch [System.Windows.Automation.ElementNotAvailableException] {
        continue
    }
}
[Console]::WriteLine($state)

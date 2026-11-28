# Shared helpers for the Windows backup/restore scripts.
# Secrets are read from .env and passed to PostgreSQL tools only through
# PGPASSWORD, never on the command line and never printed.

function Read-DotEnv {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "Missing .env file: $Path"
    }

    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) { continue }
        $separator = $trimmed.IndexOf('=')
        if ($separator -lt 1) { continue }

        $key = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value.Substring(0, 1)
            $last = $value.Substring($value.Length - 1, 1)
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        $values[$key] = $value
    }
    return $values
}

function Get-DbConfig {
    param([Parameter(Mandatory = $true)][string]$ProjectRoot)

    $values = Read-DotEnv -Path (Join-Path $ProjectRoot '.env')
    foreach ($name in @('DB_NAME', 'DB_USER', 'DB_HOST', 'DB_PORT')) {
        if (-not $values.ContainsKey($name) -or -not $values[$name]) {
            throw "Missing $name in .env"
        }
    }

    return [pscustomobject]@{
        Name     = $values['DB_NAME']
        User     = $values['DB_USER']
        Password = $values['DB_PASSWORD']
        Host     = $values['DB_HOST']
        Port     = $values['DB_PORT']
    }
}

function Assert-Command {
    param([Parameter(Mandatory = $true)][string]$Name)
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "PostgreSQL tool '$Name' was not found on PATH. Add the PostgreSQL bin folder to PATH."
    }
}

function Set-PgPassword {
    param([string]$Password)
    if ($Password) { $env:PGPASSWORD = $Password }
}

function Restore-PgPassword {
    param([string]$Previous)
    if ($null -eq $Previous) {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    } else {
        $env:PGPASSWORD = $Previous
    }
}

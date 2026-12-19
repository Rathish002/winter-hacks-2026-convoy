const istDateTimeFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

const istTimeFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

const istAxisFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  hour: "numeric",
  minute: "2-digit",
  hour12: false,
});

const istDateOnlyFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});

export function formatIstDate(epochSec: number): string {
  return istDateOnlyFormatter.format(new Date(epochSec * 1000));
}

const inrFormatter = new Intl.NumberFormat("en-IN", {
  maximumFractionDigits: 0,
});

export function formatIstDateTime(epochSec: number): string {
  return istDateTimeFormatter.format(new Date(epochSec * 1000));
}

export function formatIstTime(epochSec: number): string {
  return istTimeFormatter.format(new Date(epochSec * 1000));
}

export function formatIstAxis(epochSec: number): string {
  return istAxisFormatter.format(new Date(epochSec * 1000));
}

export function formatIstRange(fromEpoch: number, toEpoch: number): string {
  return `${formatIstDateTime(fromEpoch)} – ${formatIstDateTime(toEpoch)} IST`;
}

export function formatInr(amount: number): string {
  return `₹${inrFormatter.format(Math.round(amount))}`;
}

export function formatDuration(seconds: number): string {
  const totalMin = Math.max(0, Math.round(seconds / 60));
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  if (hours === 0) {
    return `${mins} min`;
  }
  if (mins === 0) {
    return `${hours} h`;
  }
  return `${hours} h ${mins} min`;
}

export function formatSignedDelay(delayMin: number): string {
  const rounded = Math.round(delayMin);
  if (rounded === 0) {
    return "0 m";
  }
  const sign = rounded > 0 ? "+" : "-";
  const abs = Math.abs(rounded);
  const hours = Math.floor(abs / 60);
  const mins = abs % 60;
  if (hours === 0) {
    return `${sign}${mins} m`;
  }
  if (mins === 0) {
    return `${sign}${hours} h`;
  }
  return `${sign}${hours} h ${mins} m`;
}

export function istLocalInputToIso(localValue: string): string {
  const trimmed = localValue.trim();
  if (!trimmed) {
    return "";
  }
  if (/[zZ]|[+-]\d{2}:\d{2}$/.test(trimmed)) {
    return trimmed;
  }
  return trimmed.length === 16 ? `${trimmed}:00+05:30` : `${trimmed}+05:30`;
}

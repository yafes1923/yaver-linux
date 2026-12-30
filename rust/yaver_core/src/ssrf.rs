//! Security-critical SSRF IP normalization & non-global target validation.
//!
//! Handles canonical IPv4/IPv6, IPv6-embedded IPv4 (IPv4-mapped `::ffff:0:0/96`,
//! IPv4-compatible `::/96` excluding `::` and `::1`, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`),
//! disguised IPv4 (decimal, hex, octal, short-dotted like `127.1`, `0x7f000001`),
//! zone indices (`fe80::1%eth0`), trailing dots, and cloud metadata hosts.

use serde_json::json;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

const METADATA_HOSTS: &[&str] = &[
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.google.com",
    "100.100.100.200",
];

fn extract_embedded_ipv4(v6: Ipv6Addr) -> Option<Ipv4Addr> {
    if let Some(mapped) = v6.to_ipv4_mapped() {
        return Some(mapped);
    }
    let oct = v6.octets();
    // NAT64 well-known prefix (RFC 6052): 0064:ff9b::/96
    if oct[0..12] == [0x00, 0x64, 0xff, 0x9b, 0, 0, 0, 0, 0, 0, 0, 0] {
        return Some(Ipv4Addr::new(oct[12], oct[13], oct[14], oct[15]));
    }
    // 6to4 (RFC 3056): 2002::/16 embeds IPv4 in bytes 2..6
    if oct[0] == 0x20 && oct[1] == 0x02 {
        return Some(Ipv4Addr::new(oct[2], oct[3], oct[4], oct[5]));
    }
    // IPv4-compatible (RFC 4291 §2.5.5.1): ::a.b.c.d (exclude :: and ::1)
    if oct[0..12] == [0u8; 12] && v6 != Ipv6Addr::UNSPECIFIED && v6 != Ipv6Addr::LOCALHOST {
        return Some(Ipv4Addr::new(oct[12], oct[13], oct[14], oct[15]));
    }
    None
}

fn parse_alt_u32(part: &str) -> Option<u64> {
    if part.is_empty() {
        return None;
    }
    if let Some(hex) = part.strip_prefix("0x").or_else(|| part.strip_prefix("0X")) {
        if hex.is_empty() || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        return u64::from_str_radix(hex, 16).ok();
    }
    if part.len() > 1 && part.starts_with('0') {
        if !part.bytes().all(|b| (b'0'..=b'7').contains(&b)) {
            return None;
        }
        return u64::from_str_radix(part, 8).ok();
    }
    if !part.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    part.parse::<u64>().ok()
}

/// Parse inet_aton-style IPv4 (1 to 4 parts in decimal, octal, or hex).
fn parse_inet_aton(s: &str) -> Option<Ipv4Addr> {
    let parts: Vec<&str> = s.split('.').collect();
    if parts.is_empty() || parts.len() > 4 {
        return None;
    }
    let mut vals = Vec::with_capacity(parts.len());
    for p in &parts {
        vals.push(parse_alt_u32(p)?);
    }
    let ip_u32: u32 = match vals.len() {
        1 => {
            if vals[0] > 0xFFFF_FFFF {
                return None;
            }
            vals[0] as u32
        }
        2 => {
            if vals[0] > 0xFF || vals[1] > 0x00FF_FFFF {
                return None;
            }
            ((vals[0] as u32) << 24) | (vals[1] as u32)
        }
        3 => {
            if vals[0] > 0xFF || vals[1] > 0xFF || vals[2] > 0xFFFF {
                return None;
            }
            ((vals[0] as u32) << 24) | ((vals[1] as u32) << 16) | (vals[2] as u32)
        }
        4 => {
            if vals.iter().any(|&v| v > 0xFF) {
                return None;
            }
            ((vals[0] as u32) << 24)
                | ((vals[1] as u32) << 16)
                | ((vals[2] as u32) << 8)
                | (vals[3] as u32)
        }
        _ => return None,
    };
    Some(Ipv4Addr::from(ip_u32))
}

pub fn parse_ip_any_form(host: &str) -> (Option<IpAddr>, bool) {
    let clean = host
        .trim()
        .trim_matches(|c| c == '[' || c == ']')
        .to_ascii_lowercase();
    if clean.is_empty() {
        return (None, false);
    }
    let (zone_stripped, had_zone) = match clean.split_once('%') {
        Some((before, _)) => (before, true),
        None => (clean.as_str(), false),
    };

    if let Ok(ip) = zone_stripped.parse::<IpAddr>() {
        if let IpAddr::V6(v6) = ip
            && let Some(emb) = extract_embedded_ipv4(v6)
        {
            return (Some(IpAddr::V4(emb)), true);
        }
        return (Some(ip), had_zone);
    }

    let trimmed = zone_stripped.trim_end_matches('.');
    if trimmed != zone_stripped
        && let Ok(ip) = trimmed.parse::<IpAddr>()
    {
        if let IpAddr::V6(v6) = ip
            && let Some(emb) = extract_embedded_ipv4(v6)
        {
            return (Some(IpAddr::V4(emb)), true);
        }
        return (Some(ip), true);
    }

    if let Some(v4) = parse_inet_aton(trimmed) {
        let canonical = v4.to_string();
        return (Some(IpAddr::V4(v4)), canonical != trimmed);
    }
    (None, false)
}

pub fn is_blocked_non_global(ip: IpAddr) -> bool {
    let ip = match ip {
        IpAddr::V6(v6) => match extract_embedded_ipv4(v6) {
            Some(v4) => IpAddr::V4(v4),
            None => IpAddr::V6(v6),
        },
        other => other,
    };
    match ip {
        IpAddr::V4(v4) => {
            let o = v4.octets();
            // Explicit IETF public protocol IPs (PCP/NAT-PMP anycast)
            if v4 == Ipv4Addr::new(192, 0, 0, 9) || v4 == Ipv4Addr::new(192, 0, 0, 10) {
                return false;
            }
            // 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16,
            // 172.16.0.0/12, 192.0.0.0/24, 192.0.2.0/24, 192.168.0.0/16, 198.18.0.0/15,
            // 198.51.100.0/24, 203.0.113.0/24, 224.0.0.0/4, 240.0.0.0/4
            if o[0] == 0
                || o[0] == 10
                || (o[0] == 100 && (o[1] & 0xC0) == 64)
                || o[0] == 127
                || (o[0] == 169 && o[1] == 254)
                || (o[0] == 172 && (16..=31).contains(&o[1]))
                || (o[0] == 192 && o[1] == 0 && o[2] == 0)
                || (o[0] == 192 && o[1] == 0 && o[2] == 2)
                || (o[0] == 192 && o[1] == 168)
                || (o[0] == 198 && (o[1] == 18 || o[1] == 19))
                || (o[0] == 198 && o[1] == 51 && o[2] == 100)
                || (o[0] == 203 && o[1] == 0 && o[2] == 113)
                || o[0] >= 224
            {
                return true;
            }
            v4.is_private()
                || v4.is_loopback()
                || v4.is_link_local()
                || v4.is_broadcast()
                || v4.is_documentation()
                || v4.is_unspecified()
                || v4.is_multicast()
        }
        IpAddr::V6(v6) => {
            let s = v6.segments();
            if v6.is_unspecified() || v6.is_loopback() || v6.is_multicast() {
                return true;
            }
            // Local-use NAT64: 64:ff9b:1::/48
            if s[0] == 0x0064 && s[1] == 0xff9b && s[2] == 0x0001 {
                return true;
            }
            // ULA fc00::/7
            if (s[0] & 0xfe00) == 0xfc00 {
                return true;
            }
            // Link-local fe80::/10
            if (s[0] & 0xffc0) == 0xfe80 {
                return true;
            }
            // Documentation 2001:db8::/32 and 3fff::/20 (RFC 9637)
            if (s[0] == 0x2001 && s[1] == 0x0db8) || (s[0] == 0x3fff && (s[1] & 0xf000) == 0) {
                return true;
            }
            // Teredo 2001::/32, Benchmarking 2001:2::/48, EID/IPv6 2001:5::/32, ORCHIDv1 2001:10::/28, Discard 100::/64
            if (s[0] == 0x2001 && s[1] == 0x0000)
                || (s[0] == 0x2001 && s[1] == 0x0002 && s[2] == 0)
                || (s[0] == 0x2001 && s[1] == 0x0005)
                || (s[0] == 0x2001 && (s[1] & 0xfff0) == 0x0010)
                || (s[0] == 0x0100 && s[1] == 0 && s[2] == 0 && s[3] == 0)
            {
                return true;
            }
            // Only globally routable unicast 2000::/3 is considered global
            (s[0] & 0xe000) != 0x2000
        }
    }
}

pub fn is_blocked_metadata_host(host: &str, parsed: Option<IpAddr>) -> bool {
    let clean = host
        .trim()
        .trim_matches(|c| c == '[' || c == ']')
        .to_ascii_lowercase();
    let trimmed = clean.trim_end_matches('.');
    if METADATA_HOSTS.contains(&trimmed) {
        return true;
    }
    if let Some(ip) = parsed {
        let s = ip.to_string();
        if METADATA_HOSTS.contains(&s.as_str()) {
            return true;
        }
    }
    false
}

pub fn inspect_host_json(host: &str) -> String {
    let (ip_opt, obfuscated) = parse_ip_any_form(host);
    let metadata = is_blocked_metadata_host(host, ip_opt);
    match ip_opt {
        Some(ip) => json!({
            "ip": ip.to_string(),
            "version": if ip.is_ipv4() { 4 } else { 6 },
            "obfuscated": obfuscated,
            "blocked": is_blocked_non_global(ip),
            "metadata": metadata,
        })
        .to_string(),
        None => json!({
            "ip": null,
            "version": 0,
            "obfuscated": false,
            "blocked": false,
            "metadata": metadata,
        })
        .to_string(),
    }
}

/// Zero-allocation host classifier for hot SSRF checks.
/// Bitmask: bit0=has_ip, bit1=is_v6, bit2=obfuscated, bit3=blocked, bit4=metadata.
pub fn classify_host_packed(host: &str, out_ip: &mut [u8; 16]) -> u32 {
    let (ip_opt, obfuscated) = parse_ip_any_form(host);
    let metadata = is_blocked_metadata_host(host, ip_opt);
    let mut flags: u32 = if metadata { 1 << 4 } else { 0 };
    if let Some(ip) = ip_opt {
        flags |= 1 << 0;
        if obfuscated {
            flags |= 1 << 2;
        }
        if is_blocked_non_global(ip) {
            flags |= 1 << 3;
        }
        match ip {
            IpAddr::V4(v4) => {
                out_ip[..4].copy_from_slice(&v4.octets());
            }
            IpAddr::V6(v6) => {
                flags |= 1 << 1;
                out_ip.copy_from_slice(&v6.octets());
            }
        }
    }
    flags
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ssrf_variants() {
        let (ip, obf) = parse_ip_any_form("0x7f000001");
        assert_eq!(ip, Some(IpAddr::V4(Ipv4Addr::LOCALHOST)));
        assert!(obf);
        assert!(is_blocked_non_global(ip.unwrap()));

        let (ip2, obf2) = parse_ip_any_form("64:ff9b::169.254.169.254");
        assert_eq!(ip2, Some(IpAddr::V4(Ipv4Addr::new(169, 254, 169, 254))));
        assert!(obf2);
        assert!(is_blocked_metadata_host("64:ff9b::169.254.169.254", ip2));

        let (pub_ip, _) = parse_ip_any_form("8.8.8.8");
        assert!(!is_blocked_non_global(pub_ip.unwrap()));
    }
}

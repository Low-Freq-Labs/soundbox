//! Boundary completion for newly detected grids, after tempo/attack fitting.
//! Never translate the fitted grid to repair its opening: later hits stay exact.
use rbl_analysis::{Beat, TempoResult};

const OPENING_DOWNBEAT_MS: u32 = 50;

pub fn restore_opening_beat(grid: &mut TempoResult, samples: &[f32], rate: u32) -> bool {
    let Some(first) = grid.beats.first().copied() else { return false };
    if rate == 0 || first.time_ms == 0 || first.tempo_x100 == 0 {
        return false;
    }
    let period_ms = 6_000_000.0 / f64::from(first.tempo_x100);
    if first.beat_number == 1
        && first.time_ms <= OPENING_DOWNBEAT_MS
        && f64::from(first.time_ms) <= period_ms * 0.15
    {
        // The attack fitter can place an opening downbeat a few milliseconds
        // into a fade, soft transient or codec lead-in. Extend just that first
        // interval to the file boundary; do not shift the whole song with it.
        let opening_end = ((f64::from(first.time_ms) / 1000.0 + 0.010)
            * f64::from(rate)).ceil() as usize;
        if peak(samples, opening_end) < 1e-5 {
            return false;
        }
        grid.beats[0].time_ms = 0;
        grid.first_beat_secs = 0.0;
        return true;
    }
    let opening_ms = f64::from(first.time_ms) - period_ms;
    if (15.0..=f64::from(OPENING_DOWNBEAT_MS)).contains(&opening_ms) {
        // A short lead-in can also hide the opening row entirely. Require an
        // actual attack near its extrapolated position, with quiet before it;
        // an arbitrary later first row alone is not evidence. Preserve the
        // existing bar phase, including a genuine pickup before beat 1.
        let quiet_end = ((opening_ms - 5.0) * f64::from(rate) / 1000.0) as usize;
        let opening_end = ((opening_ms + 10.0) * f64::from(rate) / 1000.0) as usize;
        let local = peak(samples, opening_end);
        if local >= 1e-5 && peak(samples, quiet_end) < local * 0.1 {
            let number = (first.beat_number + 2) % 4 + 1;
            grid.beats.insert(0, Beat { beat_number: number, time_ms: 0, ..first });
            grid.first_beat_secs = 0.0;
            return true;
        }
    }
    // Recover the omitted beat immediately before beat 2. A distinct offset,
    // silent opening or different bar phase does not establish a missing 1.
    if first.beat_number != 2 || (f64::from(first.time_ms) - period_ms).abs() > 15.0 {
        return false;
    }
    let local = peak(samples, (rate as usize * 30 / 1000).max(1));
    if local < 1e-5
        || peak(samples, (rate as usize / 1000).max(1)) < local * 0.01
        || peak(samples, (rate as usize * 4 / 1000).max(1)) < local * 0.1
    {
        return false;
    }
    grid.beats.insert(0, Beat { beat_number: 1, time_ms: 0, ..first });
    grid.first_beat_secs = 0.0;
    true
}

fn peak(samples: &[f32], count: usize) -> f32 {
    samples.iter().take(count).fold(0.0, |peak, sample| peak.max(sample.abs()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn grid(first_ms: u32, number: u16) -> TempoResult {
        TempoResult {
            bpm: 120.0, confidence: 1.0, first_beat_secs: f64::from(first_ms) / 1000.0,
            segments: Vec::new(),
            beats: vec![Beat { beat_number: number, time_ms: first_ms, tempo_x100: 12000 },
                        Beat { beat_number: number % 4 + 1, time_ms: first_ms + 500, tempo_x100: 12000 }],
        }
    }

    #[test]
    fn soft_and_codec_openings_extend_only_the_first_downbeat() {
        for first_ms in [2, 24, 30, 50] {
            let mut result = grid(first_ms, 1);
            let later = result.beats[1..].to_vec();
            let mut samples = vec![0.0; 800];
            samples[first_ms as usize * 8] = 0.5;
            assert!(restore_opening_beat(&mut result, &samples, 8000));
            assert_eq!(result.beats[0].time_ms, 0);
            assert_eq!(result.first_beat_secs, 0.0);
            assert_eq!(&result.beats[1..], later);
            assert_eq!(result.bpm, 120.0);
            assert!(!restore_opening_beat(&mut result, &samples, 8000));
        }
    }

    #[test]
    fn pickups_deliberate_offsets_and_silence_remain_exact() {
        for (first_ms, number) in [(24, 2), (30, 4), (51, 1), (113, 1), (250, 1)] {
            let mut result = grid(first_ms, number);
            let before = result.beats.clone();
            assert!(!restore_opening_beat(&mut result, &[0.5; 2400], 8000));
            assert_eq!(result.beats, before);
        }
        let mut result = grid(30, 1);
        let before = result.beats.clone();
        assert!(!restore_opening_beat(&mut result, &[0.0; 800], 8000));
        assert!(!restore_opening_beat(&mut result, &[0.5; 800], 0));
        assert_eq!(result.beats, before);
    }

    #[test]
    fn omitted_soft_opening_keeps_the_detected_bar_phase_and_later_rows() {
        let mut result = grid(530, 1);
        let later = result.beats.clone();
        let mut samples = vec![0.0; 800];
        samples[240] = 0.5;
        assert!(restore_opening_beat(&mut result, &samples, 8000));
        assert_eq!(result.beats[0].time_ms, 0);
        assert_eq!(result.beats[0].beat_number, 4);
        assert_eq!(&result.beats[1..], later);
    }
}

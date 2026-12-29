//! How the window follows the hand that drags the mascot. The page swings the
//! mascot by the speeds told from here (`src/desktop/swing.ts` in the UI).

use std::time::Duration;

/// The window comes under the hand in this time, by an ease-out curve. The
/// page moves a mascot on its walk back by the same one (LIFT_DURATION_MS).
const LIFT: f64 = 0.24;
/// How long back the hand's speed is looked at.
const FEELS: f64 = 0.045;

type Pair = (f64, f64);

/// The hand that has it: which point of the window is under the cursor, and
/// how fast it moves, in screen pixels a second.
#[derive(Debug, Clone)]
pub struct Hand {
    from: Pair,
    to: Pair,
    since: f64,
    last: Pair,
    pub speed: Pair,
    /// It opened: the mascot stays here.
    pub let_go: bool,
}

impl Hand {
    /// `from` is under the cursor (at `cursor` on the screen), `to` comes there.
    pub fn new(from: Pair, to: Pair, cursor: Pair) -> Self {
        Self {
            from,
            to,
            since: 0.0,
            last: cursor,
            speed: (0.0, 0.0),
            let_go: false,
        }
    }

    /// The cursor is at `cursor` after `dt`: the point of the window under it.
    pub fn moved(&mut self, cursor: Pair, dt: Duration) -> Pair {
        let dt = dt.as_secs_f64().max(0.001);
        let new = 1.0 - (-dt / FEELS).exp();
        self.speed.0 += ((cursor.0 - self.last.0) / dt - self.speed.0) * new;
        self.speed.1 += ((cursor.1 - self.last.1) / dt - self.speed.1) * new;
        self.last = cursor;
        self.since += dt;
        let left = (1.0 - (self.since / LIFT).min(1.0)).powi(3);
        (
            self.to.0 + (self.from.0 - self.to.0) * left,
            self.to.1 + (self.from.1 - self.to.1) * left,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TICK: Duration = Duration::from_millis(8);

    #[test]
    fn the_window_comes_under_the_hand_smoothly_and_stays_there() {
        let mut hand = Hand::new((500.0, 630.0), (480.0, 570.0), (10.0, 10.0));
        let mut last = 630.0;
        for _ in 0..40 {
            let y = hand.moved((10.0, 10.0), TICK).1;
            assert!(y <= last && last - y < 8.0);
            last = y;
        }
        assert_eq!(hand.moved((10.0, 10.0), TICK), (480.0, 570.0));
    }

    #[test]
    fn it_feels_how_fast_the_hand_is_and_when_it_stops() {
        let mut hand = Hand::new((0.0, 0.0), (0.0, 0.0), (0.0, 0.0));
        for i in 1..=30 {
            hand.moved((8.0 * i as f64, 0.0), TICK);
        }
        assert!((hand.speed.0 - 1000.0).abs() < 20.0);
        for _ in 0..20 {
            hand.moved((240.0, 0.0), TICK);
        }
        assert!(hand.speed.0 < 50.0);
    }
}

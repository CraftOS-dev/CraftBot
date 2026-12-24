//! Where the mascot stands: the point between its feet, kept as a share of
//! the screen's work area, so it survives another resolution, a moved
//! taskbar and an unplugged screen.

use serde::{Deserialize, Serialize};
use std::path::Path;

/// Near the bottom of the work area it stands on it (the taskbar's edge).
const GROUND_REACH: f64 = 46.0;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Area {
    pub left: f64,
    pub top: f64,
    pub width: f64,
    pub height: f64,
}

impl Area {
    pub fn right(&self) -> f64 {
        self.left + self.width
    }
    pub fn bottom(&self) -> f64 {
        self.top + self.height
    }
    /// How far a point is from the area; 0 inside.
    pub fn distance(&self, x: f64, y: f64) -> f64 {
        let dx = (self.left - x).max(x - self.right()).max(0.0);
        let dy = (self.top - y).max(y - self.bottom()).max(0.0);
        dx.hypot(dy)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Place {
    /// The screen's name; the main screen when it is not there.
    pub screen: Option<String>,
    /// 0 (left) to 1 (right), 0 (top) to 1 (bottom) of the work area.
    pub x: f64,
    pub y: f64,
}

impl Default for Place {
    /// On the taskbar, right of the middle, clear of the clock.
    fn default() -> Self {
        Self {
            screen: None,
            x: 0.82,
            y: 1.0,
        }
    }
}

impl Place {
    pub fn load(path: &Path) -> Self {
        std::fs::read_to_string(path)
            .ok()
            .and_then(|raw| serde_json::from_str::<Place>(&raw).ok())
            .filter(|p| (0.0..=1.0).contains(&p.x) && (0.0..=1.0).contains(&p.y))
            .unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> std::io::Result<()> {
        let part = path.with_extension("part");
        std::fs::write(&part, serde_json::to_string(self)?)?;
        std::fs::rename(&part, path)
    }

    /// The point in the area, with a mascot of `size` (in the area's own
    /// pixels) whole on the screen.
    pub fn point(&self, area: Area, size: f64) -> (f64, f64) {
        within(
            area,
            size,
            area.left + self.x * area.width,
            area.top + self.y * area.height,
        )
    }

    /// The place for a point the mascot was put down at.
    pub fn at(screen: Option<String>, area: Area, size: f64, scale: f64, x: f64, y: f64) -> Self {
        let (x, mut y) = within(area, size, x, y);
        if area.bottom() - y < GROUND_REACH * scale {
            y = area.bottom();
        }
        Self {
            screen,
            x: ((x - area.left) / area.width).clamp(0.0, 1.0),
            y: ((y - area.top) / area.height).clamp(0.0, 1.0),
        }
    }
}

fn within(area: Area, size: f64, x: f64, y: f64) -> (f64, f64) {
    let half = size / 2.0;
    (
        x.min(area.right() - half).max(area.left + half),
        y.min(area.bottom()).max(area.top + size),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    const AREA: Area = Area {
        left: 0.0,
        top: 0.0,
        width: 1920.0,
        height: 1040.0,
    };

    #[test]
    fn near_the_taskbar_it_stands_on_it() {
        let put = |y| Place::at(None, AREA, 96.0, 1.0, 900.0, y);
        assert!(put(1010.0).y == 1.0 && put(2000.0).y == 1.0);
        assert_eq!(put(700.0).point(AREA, 96.0), (900.0, 700.0));
    }

    #[test]
    fn it_is_whole_on_the_screen_wherever_it_is_put() {
        for (x, y) in [(-50.0, -50.0), (5000.0, 10.0), (0.0, 1040.0)] {
            let (x, y) = Place::at(None, AREA, 96.0, 1.0, x, y).point(AREA, 96.0);
            assert!((48.0..=1872.0).contains(&x) && (96.0..=1040.0).contains(&y));
        }
    }

    #[test]
    fn it_keeps_its_place_on_another_resolution() {
        let place = Place::at(None, AREA, 96.0, 1.0, 1700.0, 1040.0);
        let small = Area {
            left: 0.0,
            top: 0.0,
            width: 1280.0,
            height: 680.0,
        };
        let (x, y) = place.point(small, 96.0);
        assert!((x - 1133.0).abs() < 1.0 && y == 680.0);
    }

    #[test]
    fn a_damaged_file_gives_the_first_place() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("mascot.json");
        assert_eq!(Place::load(&path), Place::default());
        std::fs::write(&path, r#"{"screen":null,"x":9,"y":0.5}"#).unwrap();
        assert_eq!(Place::load(&path), Place::default());
        let place = Place {
            screen: Some("A".into()),
            x: 0.25,
            y: 0.5,
        };
        place.save(&path).unwrap();
        assert_eq!(Place::load(&path), place);
    }
}

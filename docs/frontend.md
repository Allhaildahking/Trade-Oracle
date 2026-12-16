# Trade Oracle frontend

The frontend in `frontend/` is a responsive, local, read-only report viewer.

## Run

Open `frontend/index.html` in a modern browser. Select **Import analysis** and choose a JSON file containing an `assessments` or `results` array. Each item may contain `instrument`, `decision`, `direction`, `weighted_score`, `risk_reward`, `entry`, `stop_loss`, `take_profit`, and a `reasons` array. The analysis column expands to show each reason safely as text. Optional report timestamps are `checked_at`, `timestamp`, or `generated_at`.

## Scope and safety

This frontend does not connect to a broker, retrieve live prices, or submit orders. It makes no claim that a market feed or MT5 terminal is connected. The dashboard is a report viewer until a separately authenticated local API is implemented and security-reviewed. Execution controls must not be exposed through a public browser endpoint.

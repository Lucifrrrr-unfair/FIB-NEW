# FIB Bot

Open-source release of the FIB bot (Python).

## Requirements
- Python 3.11
- An `.env` based on `.env.example`

## Setup
```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

## Run
```bash
python FIB/bot.py
```

## Docker
```bash
docker build -t fib-bot .
docker run --env-file .env -p 8000:8000 fib-bot
```

## Testing
```bash
pytest -q
```

## Contributing
See `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md`.

## License
Apache-2.0. See `LICENSE`.

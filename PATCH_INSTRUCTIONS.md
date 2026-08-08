# KADE Image Studio v0.2 update

Copy this folder's contents into the root of your existing KADE repository, replacing matching files.

Then run:

```bash
cd ~/Documents/KADE
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Confirm the updated UI works first. Then optionally install background removal:

```bash
chmod +x scripts/install_image_ai.sh
./scripts/install_image_ai.sh
```

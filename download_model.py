import os
import urllib.request
import zipfile
from pathlib import Path
from tqdm import tqdm

# Create models directory
models_dir = Path("models")
models_dir.mkdir(exist_ok=True)

# Model URL and filename
model_url = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
model_name = "vosk-model-small-en-us-0.15.zip"
model_path = models_dir / model_name

print(f"Downloading {model_name}...")
print("This may take a few minutes...")

# Download with progress bar
def download_with_progress(url, filepath):
    class ProgressBar:
        def __init__(self):
            self.pbar = None
            
        def __call__(self, block_num, block_size, total_size):
            if self.pbar is None:
                self.pbar = tqdm(total=total_size, unit='B', unit_scale=True, miniters=1)
            self.pbar.update(block_size)
            
        def close(self):
            if self.pbar:
                self.pbar.close()
    
    progress = ProgressBar()
    try:
        urllib.request.urlretrieve(url, filepath, progress)
    finally:
        progress.close()

try:
    download_with_progress(model_url, model_path)
    print(f"\n✓ Downloaded successfully!")
    
    print(f"Extracting {model_name}...")
    with zipfile.ZipFile(model_path, 'r') as zip_ref:
        zip_ref.extractall(models_dir)
    
    # Remove the zip file
    os.remove(model_path)
    
    print("✓ Extracted successfully!")
    print(f"\n✓ Model ready at: {models_dir / 'vosk-model-small-en-us-0.15'}")
    print("\nYour app is now ready to run!")
    
except Exception as e:
    print(f"✗ Error: {e}")
    print("Please download manually from: https://alphacephei.com/vosk/models/")

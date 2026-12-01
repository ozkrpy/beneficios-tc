import sys
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

# List of your scraper files
SCRIPTS = [
    "scrap-basa.py",
    "scrap-continental.py",
    "scrap-cooperativa_universitaria.py",
    "scrap-paraguayo_japonesa.py",
    "scrap-itau.py",
]

def run_scraper(script_name):
    """Executes a single python script as a subprocess."""
    print(f"[*] Thread launched for: {script_name}")
    try:
        # Added "-X" and "utf8" to force Python into UTF-8 mode
        # Added encoding="utf-8" to handle the captured output properly
        result = subprocess.run(
            [sys.executable, "-X", "utf8", script_name], 
            capture_output=True, 
            text=True,
            encoding="utf-8" 
        )
        
        if result.returncode == 0:
            print(f"[✓] SUCCESS: {script_name}")
            
            # Save the logs to a text file named after the script
            log_filename = f"LOG-{script_name.replace('.py', '')}.log"
            with open(log_filename, 'w', encoding='utf-8') as log_file:
                log_file.write(result.stdout)
        else:
            print(f"\n[-] ERROR in {script_name}:\n{result.stderr}")                
            
    except Exception as e:
        print(f"[-] FAILED to execute {script_name}: {str(e)}")

def main():
    print("==================================================")
    print("[*] Launching Master Parallel Scraping Pipeline...")
    print("==================================================\n")
    
    start_time = time.time()
    
    # Launch all scripts in parallel using a Thread Pool
    # max_workers=len(SCRIPTS) ensures they all run at the exact same time
    with ThreadPoolExecutor(max_workers=len(SCRIPTS)) as executor:
        executor.map(run_scraper, SCRIPTS)
        
    elapsed_time = time.time() - start_time
    print(f"\n[✓] All parallel scraping tasks completed in {elapsed_time:.2f} seconds.")

if __name__ == "__main__":
    main()
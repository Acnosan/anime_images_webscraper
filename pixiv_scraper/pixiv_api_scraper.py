import os
import requests
from selenium.webdriver import firefox,chrome,Firefox,Chrome
import selenium.webdriver as SW
from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.firefox import GeckoDriverManager
from lib_cookies import PixivCookies
import concurrent.futures as THREAD
from datetime import datetime
from tqdm import tqdm
from threading import Lock
from urllib3.util.retry import Retry

MAX_WORKERS_EXTRACT_SRCS = 10
MAX_WORKERS_DOWNLOAD_IMAGES = 10

class PixivScraper():

    def __init__(self,tag: str,max_images_posts: int,page_idx: int,output_folder: str,file_name: str, browser: str,pixiv_cookies_manager: PixivCookies):
        self.base_url = "https://www.pixiv.net/en"
        self.login_path = "https://accounts.pixiv.net/login"
        self.tag = tag
        self.max_images_posts = max_images_posts
        self.page_idx = page_idx
        self.output_folder = output_folder
        self.file_name = file_name
        self.browser = browser
        self.pixiv_cookies_manager = pixiv_cookies_manager
        self.driver = None
        self.session = requests.Session()
        self.progress_bar = tqdm(
                total=self.max_images_posts,
                desc="Scraping Images",
                unit="Image",
                bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]",
                colour='red',
                leave=True
            ) 
        self.lock = Lock()

    def init_driver_service_options(self):
        
        options = getattr(SW,self.browser).options.Options()
        #options.add_argument('--headless')
        #options.add_argument('--no-sandbox')  # Bypass OS security model, required in some environments
        options.add_argument('--disable-dev-shm-usage')  # Overcome limited resource problems
        #options.add_argument('--disable-gpu')  # Disable GPU hardware acceleration
        options.add_argument('--disable-infobars')  # Disable infobars
        options.add_argument('--disable-notifications')  # Disable notifications
        # Memory optimizations
        options.add_argument('--disable-extensions')  # Disable extensions
        options.add_argument('--disable-popup-blocking')  # Disable popup blocking
        options.add_argument('--dns-prefetch-disable')
        options.add_argument("--window-size=1280,720")
        if self.browser == 'firefox':
            service = firefox.service.Service(GeckoDriverManager().install()) #type: ignore
            driver = Firefox(service=service,options=options)
        else:
            service = chrome.service.Service(ChromeDriverManager().install()) #type: ignore
            driver = Chrome(service=service,options=options)
        return driver

    def _make_session(self) -> requests.Session :
        session = self.session
        adapter = requests.adapters.HTTPAdapter( #type: ignore
            pool_connections=15,
            pool_maxsize=30,
            max_retries=Retry(
                total=3,
                backoff_factor=1,  # Wait: 1s, 2s, 4s, etc.
                status_forcelist=[503]
            )
        )
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Referer": self.base_url
        })
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        try:
            cookies = self.pixiv_cookies_manager._wait_load_cookies()
            if cookies:
                for cookie in cookies:
                    session.cookies.set(cookie['name'], cookie['value'])
        except Exception as e:
            print(f"Exception During Session Configuration .. {e}")
        return session
    
    def extract_posts(self) -> list[int] | None:
        headers = {
            "Referer": f"{self.base_url}/tags/{self.tag}/illustrations" + (f"?p={self.page_idx}" if self.page_idx>1 else ''),
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        }
        
        all_ids = []
        search_url = f"https://www.pixiv.net/ajax/search/illustrations/{self.tag}"
        try:
            response = requests.get(search_url,headers=headers)
            print(f"\nLoading on page {self.page_idx}\n")
            if response.status_code != 200:
                print(f"{response.status_code} is the status code : not 200")
                return None 
            illust = response.json().get('body',{}) .get("illust",{}).get("data",[])
            all_ids = [ post_id.get('id', None) for post_id in illust if post_id.get('id', None)]
            if self.max_images_posts >= len(all_ids):
                self.page_idx +=1
            return all_ids[:self.max_images_posts]
        except Exception as e:
            print(f"Error occurred in extract_posts: {e}")
            return None

    def extract_srcs(self,post_id: int) -> list[tuple[str, int]] | None:
        images_srcs = []
        url = f"https://www.pixiv.net/ajax/illust/{post_id}/pages"
        try:
            response = requests.get(url)
            if response.status_code != 200:
                print(f"{response.status_code} is the status code : not 200")
                return None
            images_srcs = [ (url.get("urls",{}).get("original","regular"), post_id) for url in response.json().get('body', None) if response.json().get('body', None) is not None ]
        except Exception as e:
            print(f"Error processing post {post_id}: {str(e)}")
            return None
        return images_srcs

    def download_image(self,session: requests.Session ,idx: int,image_src: str,post_id: int):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        image_name = f"{self.file_name}_{idx + 1:04d}_{timestamp}.jpg"
        image_path = os.path.join(self.output_folder, image_name)
        try:
            headers = {
                "Referer": f"{self.base_url}/artworks/{post_id}",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            }
            response = session.get(image_src,headers=headers)
            if response.status_code != 200:
                print(f"Failed to fetch image {image_src}")
                return
            response.raise_for_status() 
            try:
                with open(image_path, 'wb') as image:
                    image.write(response.content)
                with self.lock:
                    self.progress_bar.update(1)
                    # time.sleep(0.0005)
            except Exception as e:
                print(f"Image {image_src} Is Not Downloaded")
        except Exception as e:
            print(f"Error downloading image {image_name}:{e}")

    def multi_threading_extract_srcs(self, posts_ids: list[int]) -> list[tuple[str, int]] | None:
        print("Multi Threading Of SRCs Extraction BEGIN....")
        all_results = []
        with THREAD.ThreadPoolExecutor(max_workers=MAX_WORKERS_EXTRACT_SRCS) as EXE:
            try:
                results = EXE.map(self.extract_srcs, posts_ids)
                if results:
                    all_results = [ (elem1, elem2) for result in results if result for elem1, elem2 in result]
            except Exception as e:
                print(f"Exception Occurred During Multi Threading Extract Srcs: {e}")
                return None
        return all_results

    def multi_threading_download_images(self,images_posts: list[tuple[str, int]]) -> None:
        print("Multi Threading Of Downloading Images BEGIN....")
        self.session = self._make_session()
        images_srcs = [ elem1 for elem1,_ in images_posts]
        posts_ids = [ elem2 for _,elem2 in images_posts]
        with THREAD.ThreadPoolExecutor(max_workers=MAX_WORKERS_DOWNLOAD_IMAGES) as executor:
            executor.map(
                lambda args: self.download_image(self.session, *args),
                zip(
                    range(0, len(images_srcs)),
                    images_srcs,
                    posts_ids
                )
            )

    def scrape(self):
        try:
            os.makedirs(self.output_folder,exist_ok=True)
            if self.pixiv_cookies_manager._wait_load_cookies():
                self.driver = self.init_driver_service_options()
                
                is_cookies_created = self.pixiv_cookies_manager._wait_create_cookies(self.driver,self.base_url,self.login_path)
                if not is_cookies_created:
                    print(f"ERROR COOKIES DRIVER CREATION...")
                    return
            
            while self.max_images_posts > 0:
                retrieved_posts_ids = self.extract_posts()
                if not retrieved_posts_ids:
                    print("extract_posts returned nothing...")
                    break
                retrieved_posts_len = len(retrieved_posts_ids)
                
                try:
                    images_posts = self.multi_threading_extract_srcs(retrieved_posts_ids)
                    if not images_posts:
                        print("MultiThreading extract srcs returned nothing...")
                        break
                    self.multi_threading_download_images(images_posts)
                    self.max_images_posts = max(0, self.max_images_posts - retrieved_posts_len)
                except Exception as e:
                    print(f"Failed to process post after we retrieved the posts in scrap method: {e}")
                    continue
        except Exception as e:
            print(f"Error Occured in Scrape Method : {e}")
        finally:
            print(f"Finished.. Quiting Process START")
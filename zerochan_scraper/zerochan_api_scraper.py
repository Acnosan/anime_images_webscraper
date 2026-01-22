import os
import time
import json
import requests
import concurrent.futures as THREAD
from datetime import datetime
from bs4 import BeautifulSoup
from tqdm import tqdm
from threading import Lock
from urllib3.util.retry import Retry

MAX_WORKERS_EXTRACT_SRCS = 10
MAX_WORKERS_DOWNLOAD_IMAGES = 10
# CAUSE HERE WE WILL HAVE TWO PROCESSES THAT USES THREADS TOTAL IS 20 SO MAX POOL SIZE > 20

class ZeroChanScraper():

    def __init__(self,tag: str,max_images_posts: int,page_idx: int,output_folder: str,file_name: str):
        self.base_url = "https://www.zerochan.net"
        self.tag = tag
        self.max_images_posts = max_images_posts
        self.page_idx = page_idx
        self.output_folder = output_folder
        self.file_name = file_name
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

    def _make_session(self):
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
            "Referer":  self.base_url
        })
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        return session
    
    def extract_posts(self) -> list[int] | None:
        all_ids = []
        search_url = f"{self.base_url}/{self.tag}" + (f"?p={self.page_idx}" if self.page_idx>1 else '')

        try:
            response = self.session.get(search_url)
            if response.status_code != 200:
                print(f"{response.status_code} is the status code : not 200")
                return None

            posts_section = BeautifulSoup(response.text, 'html.parser').find('ul', class_='medium-thumbs')
            if not posts_section:
                print("No posts container found")
                return None
            all_ids = [ post.get('data-id', None) for post in posts_section.find_all('li') if post.get('data-id', None)]
            if self.max_images_posts >= len(all_ids):
                self.page_idx +=1
            return all_ids[:self.max_images_posts]
        except Exception as e:
            print(f"Error occurred in extract_posts: {e}")
            return None

    def extract_srcs(self,post_id: int) -> tuple[str, int] | None:
        search_url = f"https://www.zerochan.net/{post_id}"
        try:
            response = self.session.get(search_url)
            if response.status_code != 200:
                print(f"{response.status_code} is the status code : not 200")
                return None
            
            script_tag =  BeautifulSoup(response.text, 'html.parser').find("script", type="application/ld+json")
            if script_tag:
                image_src = json.loads(script_tag.string).get("contentUrl")
                return (str(image_src), post_id)
        except Exception as e:
            print(f"Error processing post {post_id}: {str(e)}")
        return None

    def download_image(self,session: requests.Session,idx: int,image_src: str,post_id: int):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        image_name = f"{self.file_name}_{idx + 1:04d}_{timestamp}.jpg"
        image_path = os.path.join(self.output_folder, image_name)
        try:
            headers = {
                "Referer": f"{self.base_url}/{post_id}",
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

    def multi_threading_download_images(self,images_posts:  list[tuple[str, int]]) -> None:
        print("Multi Threading Of Downloading Images BEGIN....")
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
            while self.max_images_posts > 0:

                self.session = self._make_session()
                retrieved_posts_ids = self.extract_posts()
                if not retrieved_posts_ids:
                    print("extract_posts returned nothing...")
                    break
                retrieved_posts_len = len(retrieved_posts_ids)
                try:
                    images_posts = self.multi_threading_extract_srcs(retrieved_posts_ids)
                    if not images_posts:
                        print("multithreading extract srcs returned nothing...")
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
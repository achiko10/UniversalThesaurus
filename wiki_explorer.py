import os
import django
import wikipedia
from deep_translator import GoogleTranslator

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from thesaurus.models import Node

translator = GoogleTranslator(source='en', target='ka')

def safe_translate(text):
    if not text: return ""
    try:
        return translator.translate(text)
    except:
        return text

def clean_deep_dive(term_name, parent_node=None, current_layer=1, max_layers=5):
    if current_layer > max_layers:
        return

    try:
        wikipedia.set_lang("en")
        # ვეძებთ კონკრეტულად აკადემიურ გვერდს
        search_results = wikipedia.search(f"{term_name} (discipline)") or wikipedia.search(term_name)
        page = wikipedia.page(search_results[0], auto_suggest=False)
        
        # ვთარგმნით მხოლოდ არსებით ნაწილს
        ka_title = safe_translate(page.title.split('(')[0].strip())
        # ვიღებთ მხოლოდ პირველ ორ წინადადებას (ნამდვილი თეზეურუსის განმარტება)
        summary_sentences = page.summary.split('.')[:2]
        ka_summary = safe_translate(". ".join(summary_sentences) + ".")
        
        node, created = Node.objects.get_or_create(
            name=ka_title,
            defaults={
                'parent': parent_node,
                'definition': ka_summary,
                'layer_description': f'Level {current_layer}',
                'slug': page.title.lower().replace(" ", "-")
            }
        )

        print(f"{'  ' * current_layer} [{current_layer}] დამატებულია: {ka_title}")

        # ნაცვლად links-ისა, ვიყენებთ სექციებს ან კონკრეტულ ქვეთემებს
        # აქ ვსაზღვრავთ 3 მთავარ ქვედარგს
        sub_topics = [link for link in page.links if "Outline of" in link or "Branches of" in link]
        if not sub_topics:
            sub_topics = page.links[:3] # თუ სპეციალური ბმულები არ არის

        for sub_term in sub_topics[:3]:
            clean_deep_dive(sub_term, node, current_layer + 1, max_layers)

    except Exception as e:
        print(f"გამოტოვებულია {term_name}: {e}")

if __name__ == "__main__":
    # წავშალოთ ძველი "ნაგავი" ბაზიდან დაწყებამდე
    # Node.objects.all().delete() 
    
    print("იწყება სუფთა აკადემიური თეზეურუსის აგება...")
    clean_deep_dive("Science", max_layers=5)
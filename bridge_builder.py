import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from thesaurus.models import Node

def connect_nodes(name1, name2):
    try:
        node1 = Node.objects.get(name=name1)
        node2 = Node.objects.get(name=name2)
        
        # ვამატებთ ჰორიზონტალურ კავშირს
        node1.related_nodes.add(node2)
        
        print(f"ხიდი აშენდა: '{name1}' <---> '{name2}'")
    except Node.DoesNotExist:
        print("შეცდომა: ერთ-ერთი ტერმინი ვერ მოიძებნა. დარწმუნდით, რომ ბაზაშია.")

if __name__ == "__main__":
    # მაგალითად, დავაკავშიროთ ბიოლოგიის L9 და ფიზიკის L5
    connect_nodes("ადენინი", "ატომი")
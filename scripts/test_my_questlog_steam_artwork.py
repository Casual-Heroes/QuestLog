"""Render the actual recent-game card fragment, not a parallel URL implementation."""
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from django.conf import settings
if not settings.configured:settings.configure(USE_I18N=False)
from django.template import Engine,Context
SOURCE=(Path(__file__).resolve().parents[1]/'app/questlog_web/templates/questlog_web/partials/member_home.html').read_text()
class Image(HTMLParser):
 def __init__(self,text):super().__init__();self.attrs={};self.feed(text)
 def handle_starttag(self,tag,attrs):
  if tag=='img':self.attrs=dict(attrs)
def render(name,cover,appid=359550):
 start=SOURCE.index('{% for game in member_home.recent_games %}');end=SOURCE.index('{% endfor %}',start)+len('{% endfor %}')
 html=Engine().from_string(SOURCE[start:end]).render(Context({'member_home':{'recent_games':[{'name':name,'cover_url':cover,'steam_app_id':appid,'href':'/discover/games/'}]}}))
 return html,Image(html).attrs
class RecentCoverTests(unittest.TestCase):
 def test_trademarked_rainbow_title_is_cleaned_for_lookup_but_not_display(self):
  name="Tom Clancy's Rainbow Six® Siege"
  html,image=render(name,'/api/library/cover-fallback/?name=old&sid=359550')
  params=parse_qs(urlparse(image['src']).query)
  self.assertEqual(params,{'name':["Tom Clancy's Rainbow Six Siege"],'sid':['359550'],'art':['3']})
  self.assertEqual(image['alt'],name+' cover');self.assertEqual(image['data-steam-app-id'],'359550')
 def test_marks_do_not_change_app_identity_or_become_html(self):
  _,image=render('A™ & B℠® <edition>','/api/library/cover-fallback/?name=old')
  self.assertEqual(parse_qs(urlparse(image['src']).query)['name'],['A & B <edition>'])
  self.assertEqual(image['alt'],'A™ & B℠® <edition> cover')
 def test_existing_exact_igdb_overrides_and_local_covers_are_preserved(self):
  for cover in ['/api/game-artwork/igdb/t_cover_big/cobwn8.jpg','/media/custom-game.jpg','/static/custom.webp']:
   _,image=render('Windrose',cover,3041230);self.assertEqual(image['src'],cover)
 def test_non_steam_cover_is_preserved(self):
  _,image=render('Game™','/api/library/cover-fallback/?name=Game',None)
  self.assertEqual(image['src'],'/api/library/cover-fallback/?name=Game')
if __name__=='__main__':unittest.main(verbosity=2)

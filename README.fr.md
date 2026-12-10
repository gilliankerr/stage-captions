# Stage captions : sous-titres de scène

Des sous-titres pour le théâtre en direct, sur téléphone et sur écran.

Des sous-titres en direct sur le téléphone des spectatrices et spectateurs, dans une ou
plusieurs langues. Conçu par et pour le [Théâtre Odyssey](https://odysseytheatre.ca),
compagnie professionnelle de théâtre en plein air à Ottawa, au Canada.
*[English version: README](README.md)*

Le public balaie un code QR, choisit sa langue et la taille du texte, puis lit les répliques
sur son téléphone au moment où les comédiens les disent. Aucune application à installer,
aucun compte, rien à acheter.

![Les sous-titres sur un téléphone](docs/screenshots/phone-captions.png)

> **Logiciel pilote, offert tel quel.** Le Théâtre Odyssey le met à l'essai en 2026 et 2027.
> Il a servi lors de démonstrations et sur des enregistrements de spectacles, mais pas
> encore pendant toute une série de représentations. Aucune garantie, aucun soutien
> technique. Faites un essai à une répétition avant de l'offrir au public.

**Vous êtes invités à l'essayer, à l'examiner et à vous en inspirer.**

## Comment ça marche

1. **Avant le spectacle**, la personne responsable téléverse le texte sous forme de
   tableau : une ligne par réplique, une colonne par langue.
2. **Pendant le spectacle**, l'ordinateur de la régie envoie le son de la console ou d'un
   micro de scène au serveur. Un service de reconnaissance vocale le transforme en mots.
3. **L'application suit le texte.** Elle compare les mots entendus aux répliques
   téléversées et n'avance que lorsqu'elle est sûre de l'endroit où en sont les comédiens.
   Elle n'avance jamais à l'aveugle : si le son est mauvais, les sous-titres attendent.
4. **Les téléphones affichent la réplique en cours** dans la langue choisie, en gros
   caractères.

Les sous-titres sont le texte téléversé : le libellé et les traductions sont exactement
ceux que le théâtre a approuvés. Rien n'est traduit automatiquement.

## L'essayer gratuitement sur votre ordinateur

Le mode d'essai ne nécessite aucun compte de reconnaissance vocale et ne coûte rien. Il
n'écoute pas : il fait défiler les répliques d'une courte scène inventée, pour que vous
voyiez les sous-titres avancer sur votre téléphone. Les étapes détaillées se trouvent dans
la section « Try it on your own computer, free » du [README](README.md). En bref :

```
TRY_IT=1 SETUP_PASSWORD=essai-gratuit-123 DATA_DIR=./data INSECURE_COOKIES=1 python -m app.main
```

Ouvrez ensuite <http://localhost:8080/setup>, choisissez le rôle **Admin**, puis appuyez sur
**Start captions**.

## Ce qu'il faut à un théâtre

- **Une console de son ou un micro de scène** branché à l'ordinateur portable. Envoyez à
  l'ordinateur **les voix des comédiens seulement** : un mixage séparé (un départ auxiliaire)
  des micros des comédiens, sans musique, effets sonores ni bruit de la salle.
- **Un ordinateur avec Google Chrome ou Microsoft Edge** et une connexion Internet fiable.
  Ce peut être le Mac de la régie : les sous-titres tournent en arrière-plan.
- **Le texte sous forme de tableur**, une ligne par réplique, dans la ou les langues offertes.
  Le tableau doit contenir la langue parlée sur scène, et chaque langue doit être remplie
  sur chaque ligne.
- **Le droit d'utiliser le texte** et ses traductions de cette façon.
- **Un serveur** capable de faire tourner un conteneur Docker, et **un compte de
  reconnaissance vocale** (Mistral par défaut).

## Où vont le son et le texte

L'application n'enregistre aucun son. Pendant les sous-titres, le son est transmis au
service de reconnaissance vocale. L'API payante de Mistral ne s'en sert pas pour
entraîner ses modèles et le conserve au plus 30 jours pour détecter les abus. Les
téléphones ne reçoivent que le texte des sous-titres. Les textes restent sur votre serveur.

## Questions et suggestions

Ouvrez une [demande (issue)](../../issues), en français ou en anglais. Pour signaler un
problème de sécurité en privé, voir [SECURITY.md](SECURITY.md).

## Licence

MIT. Voir [LICENSE](LICENSE). Copyright (c) 2026 Odyssey Theatre.

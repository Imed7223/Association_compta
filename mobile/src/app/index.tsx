import { Alert, Pressable, ScrollView, StyleSheet, Text } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

const menu = ['Élèves', 'Paiements', 'Dépenses', 'Rapports'];

export default function Accueil() {
  return (
    <SafeAreaView style={styles.page}>
      <ScrollView contentContainerStyle={styles.contenu}>
        <Text style={styles.titre}>Ibn Badis Compta</Text>
        {menu.map((item) => (
          <Pressable
            key={item}
            style={styles.bouton}
            onPress={() => Alert.alert(item, 'Écran à venir')}
          >
            <Text style={styles.texte}>{item}</Text>
          </Pressable>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: '#fff' },
  contenu: { padding: 20, gap: 12 },
  titre: { fontSize: 26, fontWeight: 'bold', color: '#111', marginBottom: 12 },
  bouton: { backgroundColor: '#1a73b5', padding: 18, borderRadius: 12 },
  texte: { color: '#fff', fontSize: 18, fontWeight: '600' },
});
